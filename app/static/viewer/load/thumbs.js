const TOP_SLACK = 8;
const FULL_AFTER_MS = 1000;
// A photo held on screen loads its original only if it would arrive within this, judged by the last preview or original that
// came over the network: behind a home uplink shared by album visitors it would take many seconds and slow everyone's previews.
const FULL_QUICK_MS = 2000;
// Kept by the browser, since after a reload the previews come from its cache and nothing is measured.
let link = (() => {
  try {
    const l = JSON.parse(stored("link"));
    return l?.bytesPerMs > 0 ? l : null;
  } catch {
    return null;
  }
})();
// A body under 16 KB, such as an error's, arrives too fast to time the link by.
const LINK_MIN_BYTES = 16384;
new PerformanceObserver((list) => {
  for (const e of list.getEntries()) {
    if (e.transferSize > 0 && e.encodedBodySize >= LINK_MIN_BYTES && /\/(previews|photos)\/[^/?]+(\?|$)/.test(e.name) && !e.name.includes("/api/")) {
      link = { waitMs: e.responseStart - e.requestStart, bytesPerMs: e.encodedBodySize / Math.max(1, e.responseEnd - e.responseStart) };
      store("link", JSON.stringify(link));
    }
  }
}).observe({ entryTypes: ["resource"] });
const fullArrivesSoon = (p) => !link || link.waitMs + p.bytes / link.bytesPerMs <= FULL_QUICK_MS;
const STEP_PAUSE_MS = 150;
const SPEED_WINDOW_MS = 100;
// One of the browser's six connections to the server is the event stream, and previews and pages need the others.
const THUMB_MAX = 4;
const thumbs = { limit: THUMB_MAX, active: new Set(), queue: [], paused: 0 };

function wantThumbs(imgs) {
  thumbs.queue = imgs;
  pumpThumbs();
}

function pumpThumbs() {
  while (!thumbs.paused && thumbs.active.size < Math.floor(thumbs.limit) && thumbs.queue.length > 0) {
    const t = thumbs.queue.shift();
    if (!t.isConnected || t.src) continue;
    const started = performance.now();
    const done = (ok, busy = false) => {
      if (!thumbs.active.delete(t)) return;
      const ms = performance.now() - started;
      if (ok && ms < 250) thumbs.limit = Math.min(THUMB_MAX, thumbs.limit + 1 / thumbs.limit);
      else if (busy || ms > 1000) thumbs.limit = Math.max(1, thumbs.limit / 2);
      // A busy server turns every thumb away just as fast, so the whole queue waits rather than each thumb in turn.
      const tries = t.tries ?? 0;
      if (busy && tries < BUSY_RETRIES) {
        t.removeAttribute("src");
        t.removeAttribute("alt");
        thumbs.queue.unshift(t);
        thumbs.paused ||= setTimeout(() => {
          thumbs.paused = 0;
          pumpThumbs();
        }, busyWait(tries));
        t.tries = tries + 1;
      }
      pumpThumbs();
    };
    t.onload = () => done(true);
    // An image's error does not say why, and a photo the server cannot draw must not hold back the thumbs of every other one.
    // A thumb already retried was turned away by a busy server, which asking again would only load more.
    t.onerror = () => {
      if (!thumbs.active.has(t)) return;
      if (t.tries) return done(false, true);
      fetch(t.src, { cache: "no-store" }).then(
        (r) => {
          r.body?.cancel();
          done(false, r.ok || r.status === 503 || r.status === 429);
        },
        () => done(false, true),
      );
    };
    thumbs.active.add(t);
    t.alt = t.parentNode.title;
    t.src = t.dataset.src;
  }
}
