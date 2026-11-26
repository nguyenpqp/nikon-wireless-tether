function connect(listed) {
  const es = new EventSource("events");
  es.onopen = () => {
    setOnline(true);
    // The first list was asked for before the stream subscribed, so a photo added in between shows only in a fresh count.
    if (listed) listed.then(resync);
    else sync();
    listed = null;
  };
  es.onerror = () => {
    setOnline(false);
    // The browser retries by itself unless the server answered with an error status, such as a changed album link's 403.
    if (es.readyState === EventSource.CLOSED) {
      resync();
      setTimeout(connect, 2000);
    }
  };
  es.addEventListener("photo-added", (e) => {
    const p = JSON.parse(e.data);
    // Its index counts the photos inserted before it.
    applyInserts();
    if (p.epoch !== state.epoch) return sync();
    const known = state.photos[p.index];
    if (known?.name === p.name && known.version !== p.version) return replacePhoto(p);
    const onNewest = state.total > 0 && document.activeElement === gridList.tile(state.total - 1);
    grow(Math.max(state.total, p.index + 1), [p]);
    if (onNewest) gridList.tile(state.total - 1)?.focus({ preventScroll: true });
    // The card opened by itself only because nothing had arrived yet, so the first test shot takes its place.
    if (admin.autoOpened && !$("edit").open && !admin.edited) closeSetup();
    else {
      admin.autoOpened = false;
      renderCameraStatus();
    }
  });
  es.addEventListener("photo-inserted", (e) => {
    const d = JSON.parse(e.data);
    if (d.epoch === state.epoch || d.epoch === inserts.at(-1)?.next_epoch) return queueInsert(d);
    if (d.next_epoch !== state.epoch) sync();
  });
  es.addEventListener("photos-deleted", (e) => {
    const d = JSON.parse(e.data);
    applyInserts();
    if (d.next_epoch === state.epoch) return;
    if (d.epoch === state.epoch) return removePhotos(d);
    useEpoch(d.next_epoch);
    sync();
  });
  es.addEventListener("camera", (e) => {
    cameraStatus = JSON.parse(e.data);
    renderCamera();
    renderCameraStatus();
  });
  es.addEventListener("share", () => {
    getJson("api/folder").then(renderFolder, () => {});
    // The reply to this page's own action already carries the new state.
    if ($("share").open && !shareView.acting) refreshShare();
  });
  es.addEventListener("album-renamed", () => getJson("api/folder").then(renderFolder, () => {}));
  es.addEventListener("folder-changed", (e) => {
    useEpoch(JSON.parse(e.data).epoch);
    sync();
  });
}

// The event stream is the fast path. This catches what a proxy, a mobile carrier or a sleeping tab kept from it.
const RESYNC_MS = 10000;
let resyncing = false;
async function resync() {
  // Showing a tab fires both visibilitychange and focus.
  if (document.hidden || resyncing) return;
  resyncing = true;
  try {
    const r = await fetch("api/photos?limit=1", { cache: "no-store" });
    // A changed or removed album link answers 403, and a reload shows the page that says so.
    if (r.status === 403) return location.reload();
    const page = r.ok ? await r.json() : null;
    if (page && (page.epoch !== state.epoch || page.total !== state.total)) sync();
  } catch {} finally {
    resyncing = false;
  }
}
setInterval(resync, RESYNC_MS);
document.addEventListener("visibilitychange", resync);
addEventListener("focus", resync);
addEventListener("online", resync);

// A reload keeps the history entry of an opened photo, but the page starts on the grid.
if (history.state?.opened) history.replaceState(null, "");
$("info-toggle").setAttribute("aria-expanded", String(stored("details") === "1"));
applyMode();
renderChrome();
// Beside the event stream rather than after it opens, which over a slow link costs a whole round trip.
connect(sync());
