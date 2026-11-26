const fullUrl = (p) => `photos/${encodeURIComponent(p.name)}?v=${p.received_at}`;
const thumbUrl = (p) => `thumbs/${encodeURIComponent(p.name)}?v=${p.received_at}`;
const previewUrl = (p) => `previews/${encodeURIComponent(p.name)}?v=${p.received_at}`;
const detailsUrl = (p) => `api/photos/${encodeURIComponent(p.name)}`;

// With every connection taken the server answers 503 and Retry-After at once, and an album link over its request rate 429.
// An <img> sees only an error, so images wait the server's usual 2 s.
const BUSY_MS = 2000;
const BUSY_RETRIES = 3;
// Doubling, and spread out so that viewers turned away together do not all come back together.
const busyWait = (tries, ms = BUSY_MS) => ms * 2 ** tries * (0.75 + Math.random() / 2);

async function getJson(url) {
  for (let tries = 0; ; tries++) {
    const r = await fetch(url, { cache: "no-store" });
    if ((r.status === 503 || r.status === 429) && tries < BUSY_RETRIES) {
      await new Promise((done) => setTimeout(done, busyWait(tries, Number(r.headers.get("Retry-After")) * 1000 || BUSY_MS)));
      continue;
    }
    if (!r.ok) throw new Error(`${url}: ${r.status}`);
    return r.json();
  }
}

const PAGE = 200;
const pages = new Map();
// Every render of a block's placeholders asks for it, so one that failed or came from another listing waits before it is asked again.
const PAGE_RETRY_MS = 5000;

function need(index) {
  const block = Math.floor(index / PAGE);
  if (!pages.has(block)) {
    const epoch = state.epoch;
    const forget = () => pages.get(block) === loading && pages.delete(block);
    const later = () =>
      setTimeout(() => {
        if (forget()) for (const list of lists) list.render();
      }, PAGE_RETRY_MS);
    const loading = getJson(`api/photos?before=${(block + 1) * PAGE}&limit=${PAGE}`).then((page) => {
      if (page.epoch !== epoch || epoch !== state.epoch) return later();
      if (page.total < (block + 1) * PAGE) forget();
      fill(page.photos);
    }, later);
    pages.set(block, loading);
  }
  return pages.get(block);
}

const keep = (entries) => {
  entries.forEach((p) => (state.photos[p.index] ??= p));
  likes.version++;
};

const KEEP_AROUND = 1;
function forgetFar() {
  const near = new Set();
  const around = (i) => {
    if (i === null || i < 0) return;
    const block = Math.floor(i / PAGE);
    for (let b = block - KEEP_AROUND; b <= block + KEEP_AROUND; b++) near.add(b);
  };
  for (const list of lists) list.shown().forEach(around);
  [state.current, wanted, state.total - 1].forEach(around);
  state.photos.forEach((p, i) => near.has(Math.floor(i / PAGE)) || isLiked(p) || delete state.photos[i]);
  for (const block of pages.keys()) if (!near.has(block)) pages.delete(block);
}

let renderQueued = false;
function fill(entries) {
  keep(entries);
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => {
    renderQueued = false;
    for (const list of lists) list.render();
    forgetFar();
    renderChrome();
  });
}

function loadDetails(p) {
  p.loading ??= getJson(detailsUrl(p)).then(
    (d) => (p.details = d),
    () => (p.loading = null),
  );
  return p.loading;
}

function grow(total, entries) {
  const before = state.total;
  if (total <= before) return fill(entries);
  keep(entries);
  const picking = wanted !== state.current;
  const follow = !likes.filter && state.mode === "single" && !picking && (state.current === null || (state.current === before - 1 && !isZoomed()));
  const anchors = lists.map((list) => list.anchor());
  state.total = total;
  lists.forEach((list, i) => list.restore(anchors[i]));
  if (before > 0) for (let i = before; i < total; i++) gridList.tile(i)?.classList.add("fresh");
  if (follow) flipTo(total - 1);
  else if (before > 0 && !(viewName() === "grid" && anchors[0]?.top)) state.unseenNew = true;
  forgetFar();
  renderChrome();
}

// A hidden grid cancels the animation, and showing it again would replay it on every tile still marked.
for (const type of ["animationend", "animationcancel"]) grid.addEventListener(type, (e) => e.target.classList.remove("fresh"));

function replacePhoto(p) {
  // Kept until the new details arrive, so the photo on screen keeps its size meanwhile.
  p.details = state.photos[p.index].details;
  state.photos[p.index] = p;
  // Tile image URLs carry the old received_at.
  for (const list of lists) list.rebuild(p.index);
  if (state.current === p.index) showImage(p);
  renderChrome();
}
