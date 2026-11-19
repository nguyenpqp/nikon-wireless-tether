function setOnline(on) {
  $("status").dataset.state = on ? "on" : "off";
  $("dot").title = on ? "Máy chủ: đã kết nối" : "Máy chủ: mất kết nối, đang thử lại…";
  $("dot").setAttribute("aria-label", $("dot").title);
  $("offline").hidden = on;
}

function renderFolder(f) {
  const local = f.path !== null;
  $("folder").hidden = false;
  $("folder").classList.toggle("local", local);
  $("folder-name").textContent = f.name;
  $("folder-path-text").textContent = f.path || "";
  $("folder-label").title = local ? `Mở thư mục\n${f.path}` : f.name;
  $("folder-label").disabled = !local;
  $("change-folder").hidden = !f.can_change;
  // The PC running tether already has the file in the folder.
  document.body.classList.toggle("client", !f.local);
  state.local = f.local;
  useLikes(f.id);
  if (f.album) {
    document.title = f.name;
    $("empty").textContent = "Album chưa có ảnh.";
  }
  applyMode();
}

function resetPhotos() {
  state.photos = [];
  state.total = 0;
  state.current = null;
  wanted = null;
  state.unseenNew = false;
  pages.clear();
  for (const list of lists) list.reset();
  sel.picked.clear();
  sel.last = null;
  renderSel();
  clearPhoto();
  closeOpened();
}

function clearPhoto() {
  dropShowing();
  img.hidden = true;
  img.removeAttribute("src");
  view.w = view.h = 0;
}

// indexes is ascending and in state.epoch; the photos left keep their order, renumbered from 0.
function removePhotos({ indexes, next_epoch, total }) {
  const gone = new Set(indexes);
  forgetLikes(indexes);
  const below = (i) => {
    let lo = 0;
    let hi = indexes.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (indexes[mid] < i) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  };
  const moved = (i) => (gone.has(i) ? null : i - below(i));
  // A deleted photo's place goes to the next older photo left, or to the oldest when none is older.
  const near = (i) => {
    const older = i - below(i);
    return !gone.has(i) ? older : older > 0 ? older - 1 : total > 0 ? 0 : null;
  };
  const anchors = lists.map((list) => list.anchor());
  const focused = document.activeElement?.closest(".thumb");
  if (gone.has(state.total - 1)) state.unseenNew = false;
  const photos = [];
  state.photos.forEach((p, i) => {
    const j = moved(i);
    if (j === null) return;
    p.index = j;
    photos[j] = p;
  });
  const shown = state.current;
  state.photos = photos;
  state.total = total;
  state.epoch = next_epoch;
  pages.clear();
  state.current = shown === null ? null : moved(shown);
  wanted = state.current;
  sel.picked = new Set([...sel.picked].map(moved).filter((j) => j !== null));
  sel.last = sel.last === null ? null : near(sel.last);
  lists.forEach((list, k) => {
    // An empty list never renders, so remapped spacers would keep the old height.
    if (total === 0) return list.reset();
    list.remap(moved);
    const a = anchors[k];
    list.restore(a && !a.top ? { ...a, index: near(a.index) } : null);
  });
  if (focused && !focused.isConnected) keepFocus();
  if (shown !== null && gone.has(shown)) {
    clearPhoto();
    if (seq.count() > 0) select(seq.step(near(shown), 0));
    else closeOpened();
  }
  renderSel();
  renderChrome();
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

// One at a time: a busy server's retries can outlast a resync or a reconnect, which would ask for the same lists beside them.
let syncing = null;
function sync() {
  return (syncing ??= syncNow().finally(() => (syncing = null)));
}

async function syncNow() {
  try {
    let asked, folder, page;
    do {
      asked = state.epoch;
      [folder, page] = await Promise.all([getJson("api/folder"), getJson(`api/photos?limit=${PAGE}`)]);
      // A delete or a folder change landed while this was in flight, so the folder may be stale too.
    } while (state.epoch !== asked && page.epoch !== state.epoch);
    renderFolder(folder);
    useEpoch(page.epoch);
    grow(page.total, page.photos);
    renderChrome();
    focusNewest();
    if (folder.local && !admin.on) startAdmin();
  } catch {
    // The next successful EventSource open syncs again.
  }
}
