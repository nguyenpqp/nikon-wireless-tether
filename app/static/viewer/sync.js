function setOnline(on) {
  $("status").dataset.state = on ? "on" : "off";
  $("dot").title = on ? "Máy chủ: đã kết nối" : "Máy chủ: mất kết nối, đang thử lại…";
  $("dot").setAttribute("aria-label", $("dot").title);
  $("offline").hidden = on;
}

const changeFolderLabel = (missing) => (missing ? "Chọn thư mục khác" : "Đổi thư mục");

function renderFolder(f) {
  const local = f.path !== null;
  $("folder").hidden = false;
  $("folder").classList.toggle("local", local);
  $("folder-name").textContent = f.name;
  $("folder-path-text").textContent = f.path || "";
  $("folder-label").title = local ? `Mở thư mục\n${f.path}` : f.name;
  $("folder-label").disabled = !local;
  $("change-folder").hidden = !f.can_change;
  if (!$("change-folder").disabled) $("change-folder").querySelector("span").textContent = changeFolderLabel(f.missing);
  $("retry-folder").hidden = $("folder-error").hidden = !f.missing;
  document.body.classList.toggle("folder-missing", f.missing);
  document.body.classList.toggle("albums-missing", f.albums_missing);
  // The PC running tether already has the file in the folder.
  document.body.classList.toggle("client", !f.local);
  state.local = f.local;
  useLikes(f.id);
  if (f.album) document.title = f.name;
  if (f.missing) $("empty").textContent = "Thư mục không còn. Mở Cài máy ảnh, bấm Thử lại hoặc Chọn thư mục khác.";
  else if (f.album) $("empty").textContent = "Album chưa có ảnh.";
  else if (f.local && !f.can_change) $("empty").textContent = "Thư mục chưa có ảnh. Ảnh JPEG mới trong thư mục sẽ tự hiện ở đây.";
  else $("empty").textContent = "Đang chờ ảnh từ máy ảnh…";
  applyMode();
}

// open, when given, is the photo on screen as listed anew, and stays on screen.
function resetPhotos(open = null) {
  state.photos = [];
  state.total = 0;
  state.current = null;
  wanted = null;
  state.unseenNew = false;
  pages.clear();
  for (const list of lists) list.reset();
  if (open) {
    state.photos[open.index] = open;
    state.current = wanted = open.index;
    return;
  }
  clearPhoto();
  closeOpened();
}

function clearPhoto() {
  dropShowing();
  img.hidden = true;
  if (!holdPhoto) img.removeAttribute("src");
  view.w = view.h = 0;
}

// indexes is ascending and in state.epoch; the photos left keep their order, renumbered from 0.
function removePhotos({ indexes, next_epoch, total }) {
  const gone = new Set(indexes);
  const below = (i) => lowerBound(indexes, i);
  const moved = (i) => (gone.has(i) ? null : i - below(i));
  // A deleted photo's place goes to the next older photo left, or to the oldest when none is older.
  const near = (i) => {
    const older = i - below(i);
    return !gone.has(i) ? older : older > 0 ? older - 1 : total > 0 ? 0 : null;
  };
  const anchors = lists.map((list) => list.anchor());
  forgetLikes(indexes);
  const focused = document.activeElement?.closest(".thumb");
  if (gone.has(state.total - 1)) state.unseenNew = false;
  const shown = state.current;
  renumber({ next_epoch, total }, anchors, moved, near);
  // A removed tile that had the focus leaves it on the page body, where the next Tab starts over from the top.
  if (focused && !focused.isConnected && admin.on && viewName() === "grid") $("admin-open").focus({ preventScroll: true });
  if (shown !== null && gone.has(shown)) {
    const next = seq.count() > 0 ? seq.step(near(shown), 0) : null;
    if (state.photos[next]) dropShowing();
    else clearPhoto();
    if (next !== null) flipTo(next);
    else closeOpened();
  }
  for (const list of lists) list.mark();
  renderChrome();
}

const INSERT_MS = 2000;
let inserts = [];
let insertTimer = 0;
function queueInsert(d) {
  inserts.push(d);
  insertTimer ||= setTimeout(applyInserts, INSERT_MS);
}

function applyInserts(through) {
  const from = inserts.findIndex((d) => d.epoch === state.epoch);
  const end = inserts.findIndex((d) => d.next_epoch === through) + 1 || inserts.length;
  const batch = from < 0 ? [] : inserts.slice(from, end);
  inserts = inserts.slice(end);
  if (!inserts.length) {
    clearTimeout(insertTimer);
    insertTimer = 0;
  }
  if (batch.length) insertPhotos(batch);
}

// Each insert's index is in the listing the insert before it led to.
function insertPhotos(batch) {
  const later = (i, from) => batch.slice(from).reduce((j, d) => (j < d.index ? j : j + 1), i);
  const moved = (i) => later(i, 0);
  const added = batch.map((d, k) => ({ ...d, index: later(d.index, k + 1) }));
  renumber(batch.at(-1), lists.map((list) => list.anchor()), moved, moved, added);
  renderChrome();
}

function renumber({ next_epoch, total }, anchors, moved, near, added = []) {
  const photos = [];
  state.photos.forEach((p, i) => {
    const j = moved(i);
    if (j === null) return;
    p.index = j;
    photos[j] = p;
  });
  for (const p of added) photos[p.index] = p;
  state.photos = photos;
  state.total = total;
  state.epoch = next_epoch;
  pages.clear();
  state.current = state.current === null ? null : moved(state.current);
  wanted = state.current;
  lists.forEach((list, k) => {
    // An empty list never renders, so remapped spacers would keep the old height.
    if (total === 0) return list.reset();
    list.remap(moved);
    const a = anchors[k];
    list.restore(a && !a.top ? { ...a, index: near(a.index) } : null);
  });
}

// On load the arrow keys and Enter start from the newest photo; touch screens get no ring, and a focus the user already placed is kept.
function focusNewest() {
  if (viewName() !== "grid" || !state.total || !matchMedia("(pointer: fine)").matches) return;
  if (document.activeElement && document.activeElement !== document.body) return;
  gridList.tile(state.total - 1)?.focus({ preventScroll: true });
}

function useEpoch(epoch) {
  if (epoch === state.epoch) return;
  resetPhotos();
  state.epoch = epoch;
}

// The same folder listed anew, as when the camera moves on from an album's folder, keeps its photos where the viewer had them.
// Another folder can hold the same file names, so a new folder starts over.
async function findPlace(folder) {
  if (likes.key !== `likes:${folder.id}`) return null;
  const shown = state.photos[state.current] ?? null;
  const anchors = lists.map((list) => list.anchor()).map((a) => (a?.top ? a : a && { ...a, name: state.photos[a.index]?.name }));
  const names = new Set([shown?.name, ...anchors.map((a) => a?.name)].filter(Boolean));
  if (!names.size) return null;
  try {
    const found = await getJson(`api/photos?${asks([...names])[0]}`);
    if (found.id !== folder.id) return null;
    return { epoch: found.epoch, shown, anchors, at: new Map(found.photos.map((p) => [p.name, p])) };
  } catch {
    return null;
  }
}

// Returns the lists' anchors in the new listing, or null when the page starts over.
function usePlace({ epoch, shown, anchors, at }) {
  const now = shown && at.get(shown.name);
  if (shown && !now) {
    useEpoch(epoch);
    return null;
  }
  if (!shown) resetPhotos();
  else if (now.version === shown.version) {
    shown.index = now.index;
    resetPhotos(shown);
  } else {
    resetPhotos(now);
    showImage(now);
  }
  state.epoch = epoch;
  return anchors.map((a) => {
    if (a?.top) return a;
    const p = at.get(a?.name);
    return p ? { ...a, index: p.index } : null;
  });
}

// One at a time: a busy server's retries can outlast a resync or a reconnect, which would ask for the same lists beside them.
let syncing = null;
let syncAgain = false;
function sync() {
  if (syncing) syncAgain = true;
  return (syncing ??= syncUntilCurrent().finally(() => (syncing = null)));
}

async function syncUntilCurrent() {
  do {
    syncAgain = false;
    await syncNow();
  } while (syncAgain);
}

async function syncNow() {
  try {
    let asked, folder, page, place;
    do {
      asked = state.epoch;
      [folder, page] = await Promise.all([getJson("api/folder"), getJson(`api/photos?limit=${PAGE}`)]);
      if (inserts.some((d) => d.next_epoch === page.epoch)) applyInserts(page.epoch);
      place = page.epoch === state.epoch ? null : await findPlace(folder);
      // A delete or a folder change landed while this was in flight, so the folder may be stale too;
      // and a viewer who moved to another photo meanwhile is looked up again.
    } while (
      (state.epoch !== asked && page.epoch !== state.epoch) ||
      (place && (place.epoch !== page.epoch || place.shown !== (state.photos[state.current] ?? null)))
    );
    let anchors = null;
    if (place && page.epoch !== state.epoch) anchors = usePlace(place);
    else useEpoch(page.epoch);
    // After the old listing is gone, so a restored liked-only filter or a mode change never picks from the previous folder.
    renderFolder(folder);
    grow(page.total, page.photos);
    anchors?.forEach((a, k) => lists[k].restore(a));
    renderChrome();
    focusNewest();
    if (folder.local && !admin.on) startAdmin();
  } catch {
    // The next successful EventSource open syncs again.
  }
}
