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
  } else if (f.local && !f.can_change) $("empty").textContent = "Thư mục chưa có ảnh. Ảnh JPEG mới trong thư mục sẽ tự hiện ở đây.";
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
  sel.picked.clear();
  sel.last = null;
  renderSel();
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
  unhold();
  hidePeek();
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
    // The photo stays on screen until the next one's first copy is decoded, but stops loading.
    dropShowing();
    if (seq.count() > 0) select(seq.step(near(shown), 0));
    else {
      clearPhoto();
      closeOpened();
    }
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

// The same folder listed anew, as when the camera moves on from an album's folder, keeps its photos where the viewer had them.
// Another folder can hold the same file names, so a new folder starts over.
async function findPlace(folder, epoch) {
  if (likes.key !== `likes:${folder.id}`) return null;
  const shown = state.photos[state.current] ?? null;
  const anchors = lists.map((list) => list.anchor()).map((a) => (a?.top ? a : a && { ...a, name: state.photos[a.index]?.name }));
  const names = new Set([shown?.name, ...anchors.map((a) => a?.name)].filter(Boolean));
  if (!names.size) return null;
  try {
    const found = await getJson(`api/photos?${asks(names)[0]}`);
    if (found.epoch !== epoch || found.id !== folder.id) return null;
    return { shown, anchors, at: new Map(found.photos.map((p) => [p.name, p])) };
  } catch {
    return null;
  }
}

// Returns the lists' anchors in the new listing, or null when the page starts over.
function usePlace(epoch, { shown, anchors, at }) {
  const now = shown && at.get(shown.name);
  if (shown && !now) {
    useEpoch(epoch);
    return null;
  }
  if (!shown) resetPhotos();
  else if (now.received_at === shown.received_at) {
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
function sync() {
  return (syncing ??= syncNow().finally(() => (syncing = null)));
}

async function syncNow() {
  try {
    let asked, folder, page, place;
    do {
      asked = state.epoch;
      [folder, page] = await Promise.all([getJson("api/folder"), getJson(`api/photos?limit=${PAGE}`)]);
      place = page.epoch === state.epoch ? null : await findPlace(folder, page.epoch);
      // A delete or a folder change landed while this was in flight, so the folder may be stale too;
      // and a viewer who moved to another photo meanwhile is looked up again.
    } while ((state.epoch !== asked && page.epoch !== state.epoch) || (place && place.shown !== (state.photos[state.current] ?? null)));
    let anchors = null;
    if (place && page.epoch !== state.epoch) anchors = usePlace(page.epoch, place);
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
