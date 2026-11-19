// File names only, kept in this browser under the id the server gives: the album's, or on the admin's page the folder's.
// version moves whenever the names or the loaded photos change, and is all the filtered order needs to know of them.
// pick: single mode is to move to the newest shown photo once one is loaded, since the order changed under the one on screen.
const likes = { key: null, names: new Set(), filter: false, version: 0, pick: false };
const filterKey = () => `${likes.key}:only`;

function readLikes() {
  try {
    const names = JSON.parse(stored(likes.key));
    return Array.isArray(names) ? new Set(names.filter((n) => typeof n === "string")) : null;
  } catch {
    return null;
  }
}

function useLikes(id) {
  const key = `likes:${id}`;
  if (key === likes.key) return;
  likes.key = key;
  likes.names = readLikes() ?? new Set();
  likes.version++;
  // Kept per album or folder across reloads, as Google Photos keeps you in Favorites, while anything is liked;
  // once nothing is, it is dropped, so a photo liked later does not turn it back on.
  const kept = stored(filterKey()) === "1";
  if (kept && !likes.names.size) store(filterKey(), "0");
  setFilter(kept && likes.names.size > 0);
  for (const list of lists) list.mark();
}

// Another tab of the same album may have changed the list since; without storage the set lives as long as the page.
function rereadLikes() {
  const names = readLikes();
  if (!names) return;
  // Names this page has not looked up yet.
  if ([...names].some((n) => !likes.names.has(n))) lookup = {};
  likes.names = names;
  likes.version++;
}

function changeLikes(change) {
  rereadLikes();
  change(likes.names);
  store(likes.key, JSON.stringify([...likes.names]));
}

// Only loaded photos have a name here; the rest drop out at the next filtered lookup.
function forgetLikes(indexes) {
  const gone = indexes.map((i) => state.photos[i]?.name).filter((n) => likes.names.has(n));
  if (gone.length) changeLikes((names) => gone.forEach((n) => names.delete(n)));
}

const isLiked = (p) => !!p && likes.names.has(p.name);

// While a name is liked its photo stays in state.photos (forgetFar keeps it), so the shown order is derived from what is loaded.
let likedMemo = {};
function likedList() {
  const m = likedMemo;
  if (m.epoch === state.epoch && m.total === state.total && m.version === likes.version) return m.list;
  const list = [];
  state.photos.forEach((p, i) => i < state.total && isLiked(p) && list.push(i));
  likedMemo = { epoch: state.epoch, total: state.total, version: likes.version, list };
  return list;
}

function lowerBound(list, i) {
  let lo = 0;
  let hi = list.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (list[mid] < i) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

// The photos on screen as places 0..count-1, oldest first: every photo, or only the liked ones. Places lay out the lists and step
// the lightbox; everything else, from state.current to the delete request, keeps the server's index.
const seq = {
  count: () => (likes.filter ? likedList().length : state.total),
  at: (k) => (likes.filter ? likedList()[k] : k),
  // How many shown photos are older than index i; for a shown photo that is its place.
  rank: (i) => (likes.filter ? lowerBound(likedList(), i) : i),
  pos: (i) => {
    const k = seq.rank(i);
    return k < seq.count() && seq.at(k) === i ? k : -1;
  },
  has: (i) => seq.pos(i) >= 0,
  newest: () => (seq.count() ? seq.at(seq.count() - 1) : null),
  // The photo `by` places older than i (newer when negative), clamped to the ends; null when nothing is shown. An index not shown,
  // such as the open photo just unliked, sits between its shown neighbours, and by = 0 gives the older one (or the oldest).
  step(i, by) {
    const n = seq.count();
    if (!n) return null;
    const r = seq.rank(i);
    const shown = seq.has(i);
    if (!shown && ((by < 0 && r === n) || (by > 0 && r === 0))) return i;
    const k = shown || by > 0 ? r - by : r - by - 1;
    return seq.at(Math.min(Math.max(k, 0), n - 1));
  },
};

// The lists keep the photo at their top edge in place, picks stay among the shown photos, and every tile repaints its heart.
function reshow(change) {
  const anchors = lists.map((list) => list.anchor());
  change();
  likes.version++;
  for (const i of sel.picked) if (!seq.has(i)) sel.picked.delete(i);
  lists.forEach((list, k) => list.restore(anchors[k]));
  renderSel();
  renderChrome();
}

function toggleLike(p) {
  const on = !isLiked(p);
  reshow(() => changeLikes((names) => (on ? names.add(p.name) : names.delete(p.name))));
}

function setFilter(on) {
  if (on === likes.filter) return;
  // A pick the other order hides would still be deleted.
  if (sel.on) setSelecting(false);
  if (on) rereadLikes();
  likes.filter = on;
  // A failed lookup gets a fresh try when the viewer turns the filter on again.
  if (on && !lookup.ok) lookup = {};
  const i = state.current;
  const kept = i !== null && seq.has(i);
  if (kept) gridList.reveal(i, true);
  else grid.scrollTop = 0;
  for (const list of lists) list.render();
  if (kept) stripList.reveal(i, false);
  likes.pick = !kept && state.mode === "single";
  renderChrome();
  pickLiked();
}

// Also after a reset, which leaves single mode with no photo and grow does not follow while filtered.
function pickLiked() {
  if (state.mode !== "single") return;
  // The viewer has moved to a shown photo since.
  if (state.current !== null && seq.has(state.current)) likes.pick = false;
  if (!(likes.pick || state.current === null)) return;
  if (seq.newest() !== null) {
    likes.pick = false;
    goLive();
  } else if (likes.pick && lookupSettled()) {
    // Nothing liked is left on the server, and the photo on screen never was.
    likes.pick = false;
    state.current = wanted = null;
    clearPhoto();
    renderChrome();
  }
}

$("like").onclick = () => state.current !== null && toggleLike(state.photos[state.current]);
$("liked-only").onclick = () => {
  setFilter(!likes.filter);
  store(filterKey(), likes.filter ? "1" : "0");
};

// A request takes a few KB of names at most, and never more than the server's NAMES_MAX.
const ASK_NAMES = 100;
const ASK_CHARS = 4000;
function asks(names) {
  const parts = [];
  let part = [];
  let chars = 0;
  for (const name of names) {
    const q = `name=${encodeURIComponent(name)}`;
    if (part.length === ASK_NAMES || (part.length && chars + q.length > ASK_CHARS)) {
      parts.push(part.join("&"));
      part = [];
      chars = 0;
    }
    part.push(q);
    chars += q.length + 1;
  }
  if (part.length) parts.push(part.join("&"));
  return parts;
}

// One lookup per listing and folder, asked again after a failure only once LOOKUP_RETRY_MS has passed,
// since retrying from every render would run an album visitor into its rate limit.
const LOOKUP_RETRY_MS = 10000;
let lookup = {};
const lookupCurrent = () => lookup.epoch === state.epoch && lookup.key === likes.key;
const lookupSettled = () => lookup.ok && lookupCurrent();

function askLiked() {
  if (!likes.filter || state.epoch === null || lookupCurrent()) return;
  const mine = (lookup = { epoch: state.epoch, key: likes.key, ok: false });
  // A liked photo already loaded stays loaded, so only the others are asked for.
  const loaded = new Set();
  state.photos.forEach((p) => loaded.add(p.name));
  const names = [...likes.names].filter((name) => !loaded.has(name));
  const again = () => {
    if (lookup !== mine) return;
    lookup = {};
    renderChrome();
  };
  Promise.all(asks(names).map((q) => getJson(`api/photos?${q}`))).then((answers) => {
    // A page that moved on to another listing meanwhile asks again for that one.
    if (lookup !== mine || mine.epoch !== state.epoch) return;
    // The server answered from another folder or a newer listing than the page holds; catching up asks again.
    if (answers.some((a) => `likes:${a.id}` !== mine.key || a.epoch !== mine.epoch)) return sync().then(() => setTimeout(again, LOOKUP_RETRY_MS));
    const found = new Set(answers.flatMap((a) => a.photos.map((p) => p.name)));
    const gone = names.filter((name) => !found.has(name));
    // An empty listing may be a drive that is not mounted yet, not a folder whose photos all went.
    if (gone.length && answers.every((a) => a.total > 0)) changeLikes((set) => gone.forEach((name) => set.delete(name)));
    mine.ok = true;
    reshow(() => answers.forEach((a) => keep(a.photos)));
    pickLiked();
  }, () => setTimeout(again, LOOKUP_RETRY_MS));
}
