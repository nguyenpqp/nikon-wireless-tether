let wanted = null;
function pickOnceKnown(i, show) {
  wanted = i;
  need(i).then(() => {
    // A newer pick, or resetPhotos clearing wanted, drops this one.
    if (wanted !== i) return;
    if (state.photos[i]) show(i);
    else wanted = state.current;
  });
}

function select(i, { previewFirst = false } = {}) {
  cut();
  wanted = i;
  const p = state.photos[i];
  if (!p) return pickOnceKnown(i, select);
  const changed = state.current !== i;
  state.current = i;
  if (i === state.total - 1) state.unseenNew = false;
  if (changed || !showing) showImage(p, { previewFirst });
  for (const list of lists) list.mark();
  stripList.reveal(i, false);
  renderChrome();
  hover(hoverX);
}

// by > 0 moves toward older photos, among the shown ones.
const target = (by) => seq.step(wanted, by);
const canStep = (by) => {
  const to = wanted === null ? null : target(by);
  return to !== null && to !== wanted;
};

// The side column lays the strip out as a grid of two per row, where Up and Down move a whole row.
const stripRow = () => (getComputedStyle($("strip")).display === "grid" ? 2 : 1);

// Replaced by every showImage call, so a slow request from an earlier one never lands, even for the same photo.
let showing = null;
let shownAt = -Infinity;

// Flicking through photos would otherwise leave full camera JPEGs downloading ahead of the current preview.
function dropShowing() {
  clearTimeout(showing?.dwell);
  clearTimeout(showing?.pause);
  for (const loader of showing?.loaders ?? []) loader.removeAttribute("src");
  showing = null;
  img.classList.remove("full");
  $("loading").hidden = true;
  hideSaveHint();
}

function showImage(p, { previewFirst = false } = {}) {
  // Shown again on opening, since select() shows whenever nothing is showing.
  if (viewName() === "grid") return;
  const now = performance.now();
  const flipping = now - shownAt < STEP_PAUSE_MS;
  shownAt = now;
  dropShowing();
  const ready = decoded.has(previewUrl(p));
  const shown = (showing = { p, sharpness: ready ? 1 : 0, next: null, loaders: [], pending: 0, full: false, whenFull: null, dwell: 0, pause: 0 });
  img.hidden = false;
  img.alt = p.name;
  img.src = ready ? previewUrl(p) : thumbUrl(p);
  // Sizing from the photo's own dimensions keeps the thumbnail placeholder and the full image on the same layout.
  const thumb = lists.map((list) => list.tile(p.index)?.firstChild).find((t) => t?.naturalWidth);
  if (p.details?.width) setSize(p.details.width, p.details.height);
  else if (thumb) guessSize(thumb.naturalWidth, thumb.naturalHeight);
  else setSize(0, 0);
  loadError = false;
  showNote();
  const load = async () => {
    loadDetails(p).then(() => {
      if (showing !== shown || !p.details?.width) return;
      if (p.details.width !== view.w || p.details.height !== view.h) setSize(p.details.width, p.details.height);
      renderChrome();
    });
    const cached = await fullCached(p);
    if (showing !== shown) return;
    // A flip changes photo on the preview, since holding for a 24 MP decode reads as a slow key press or click.
    if (cached && !previewFirst) {
      shown.previewDone = true;
      loadFull(shown);
      warmNeighbours(p);
      return;
    }
    // Held on the old photo until the preview lands, so a flip never shows a thumbnail before a cached original.
    if (!cached || shown.sharpness) letGo();
    sharpen(shown, previewUrl(p), 1, (ok) => {
      shown.previewDone = true;
      if (ok) keepDecoded(previewUrl(p));
      if (shown.fullWanted || cached) loadFull(shown);
      fullIfQuick(shown);
      if (!ok) return;
      wantFull();
      warmNeighbours(p);
    });
  };
  // A held arrow key passes photos faster than their previews can be rendered, so only the photo it stops on asks for one.
  if (flipping) shown.pause = setTimeout(load, STEP_PAUSE_MS);
  else load();
  dwell();
}

function warmNeighbours(p) {
  for (const j of [seq.step(p.index, 1), seq.step(p.index, -1)]) {
    if (j === null || j === p.index) continue;
    const q = state.photos[j];
    if (q) {
      loadDetails(q);
      keepDecoded(previewUrl(q));
    } else if (j >= 0 && j < state.total) need(j);
  }
}

// Painted before it is decoded, Firefox shows nothing there for a frame, so only a preview decoded ahead replaces the thumbnail as the first copy.
const decoded = new Map();
function keepDecoded(url) {
  if (decoded.has(url)) return;
  const copy = new Image();
  copy.src = url;
  copy.decode().then(() => {
    decoded.set(url, copy);
    if (decoded.size > 8) decoded.delete(decoded.keys().next().value);
  }, () => {});
}

function dwell() {
  const shown = showing;
  if (!shown) return;
  clearTimeout(shown.dwell);
  if (viewName() !== "grid") {
    shown.dwell = setTimeout(() => {
      shown.dwelled = true;
      fullIfQuick(shown);
    }, FULL_AFTER_MS);
  }
}

// A stale copy still answers only-if-cached, but an <img> would download it again, before any preview.
const fullCached = (p) =>
  fetch(fullUrl(p), { cache: "only-if-cached", mode: "same-origin" }).then(
    (r) => {
      r.body?.cancel();
      const maxAge = Number(/max-age=(\d+)/.exec(r.headers.get("Cache-Control"))?.[1]);
      return r.ok && Date.now() - Date.parse(r.headers.get("Date")) < maxAge * 1000;
    },
    () => false,
  );

function fullIfQuick(shown) {
  if (shown.dwelled && shown.previewDone && fullArrivesSoon(shown.p)) loadFull(shown);
}

function sharpen(shown, url, sharpness, settled) {
  const loader = new Image();
  const finish = (ok) => {
    if (showing !== shown) return;
    shown.pending--;
    $("loading").hidden = shown.pending === 0;
    if (ok && sharpness > Math.max(shown.sharpness, shown.next?.sharpness ?? 0)) {
      shown.next = { src: loader.src, sharpness };
      swapWhenStill();
    }
    settled(ok, loader);
  };
  let tries = 0;
  // Decoded ahead, a 24 MP original no longer holds up the frame that first draws it.
  loader.onload = () => loader.decode().then(() => finish(true), () => finish(true));
  loader.onerror = () => {
    if (tries === BUSY_RETRIES) return finish(false);
    setTimeout(() => showing === shown && (loader.src = url), busyWait(tries++));
  };
  shown.pending++;
  $("loading").hidden = false;
  loader.src = url;
  shown.loaders.push(loader);
}

// A sharper copy that lands during an effect would change the picture under it, so it waits for the effect to end and dissolves in.
function swapWhenStill() {
  const s = showing;
  const next = s?.next;
  // A finger moving the photo would leave the fading copy behind, so the swap waits for it to lift too.
  if (!next || (moving && !moving.held) || pointers.size) return;
  s.next = null;
  s.sharpness = next.sharpness;
  const from = img.src;
  img.src = next.src;
  img.classList.toggle("full", next.sharpness === 2);
  showNote();
  if (moving) letGo({ swapped: true });
  else dissolve(from);
  if (next.sharpness === 2) fullSettled(s);
}

function fullSettled(s) {
  const then = s.whenFull;
  s.whenFull = null;
  then?.();
}

function loadFull(shown) {
  if (showing !== shown || shown.full) return;
  // The original waits for the preview, so a slow link shows a sharp preview first instead of a thumbnail behind 5 MB.
  if (!shown.previewDone) {
    shown.fullWanted = true;
    return;
  }
  shown.full = true;
  sharpen(shown, fullUrl(shown.p), 2, (ok) => {
    if (ok) return;
    letGo();
    loadError = true;
    showNote();
    fullSettled(shown);
  });
}

function wantFull() {
  const s = showing;
  if (s && !s.full && isZoomed()) loadFull(s);
}

img.addEventListener("load", () => {
  if (!view.w && !img.hidden) guessSize(img.naturalWidth, img.naturalHeight);
});
