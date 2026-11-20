function goLive() {
  const i = seq.newest();
  if (i !== null) select(i);
}

for (const b of [$("live"), $("live-lb")]) b.onclick = () => (viewName() === "grid" ? grid.scrollTo({ top: 0, behavior: "smooth" }) : goLive());

const wide = matchMedia("(min-aspect-ratio: 4/3)");

// Wide single view puts the status and folder in the photo bar and the header's buttons over the strip, so the photo sits under one row.
function placeChrome(name) {
  const side = $("bar").querySelector(".bar-side");
  const inBar = name === "single" && wide.matches;
  if (inBar === side.contains($("folder"))) return;
  if (inBar) {
    side.append($("status"), $("folder"));
    $("setup-open").before($("change-folder"));
  } else {
    document.querySelector("header h1").after($("status"), $("folder"));
    $("folder").append($("change-folder"));
  }
}

function renderView() {
  const name = viewName();
  const changed = name !== document.body.dataset.view;
  document.body.dataset.view = name;
  placeChrome(name);
  if (changed) dwell();
  // Browsers keep a displayed full-size JPEG's decoded pixels until the img is cleared.
  if (changed && name === "grid") clearPhoto();
  $("modes").hidden = cramped();
  for (const m of MODES) $(`mode-${m}`).setAttribute("aria-pressed", String(state.mode === m));
  $("rotate").setAttribute("aria-pressed", String(state.autoRotate));
  refit(false);
}

// The opened view pushed a history entry so the phone's back button returns to the grid; leaving it any other way pops that entry.
function dropOpened() {
  state.openedFromGrid = false;
  if (history.state?.opened) history.back();
}

function applyMode() {
  const mode = effectiveMode();
  const changed = mode !== state.mode;
  if (changed && state.openedFromGrid) dropOpened();
  if (changed && sel.on) setSelecting(false);
  state.mode = mode;
  renderView();
  if (!changed) return;
  if (mode === "single") {
    const i = state.current !== null && seq.has(state.current) ? state.current : seq.newest();
    if (i !== null) select(i);
  } else if (mode === "grid") revealTile();
  renderChrome();
}

function choose(mode) {
  state.preferred = mode;
  store("mode", mode);
  if (mode === "grid") closeOpened();
  if (mode === "grid" && state.mode === "single") intoTile(applyMode);
  else applyMode();
}

function openFromGrid(i) {
  // Opened at once, the view would show the photo opened before until this tile's page arrives.
  if (!state.photos[i]) return pickOnceKnown(i, () => state.openedFromGrid || openFromGrid(i));
  cut();
  const from = tileBox(i);
  state.openedFromGrid = true;
  history.pushState({ opened: true }, "");
  // A focused tile under the lightbox would reopen on Space and scroll the grid on Page Down.
  document.activeElement?.blur();
  renderView();
  select(i);
  refit(true);
  outOfTile(from);
}

function closeOpened() {
  if (!state.openedFromGrid) return;
  intoTile(() => {
    dropOpened();
    renderView();
    revealTile();
    renderChrome();
  });
  gridList.tile(state.current)?.focus({ preventScroll: true });
}


function revealTile() {
  if (state.current === null) grid.scrollTop = 0;
  else gridList.reveal(state.current, true);
  if (grid.scrollTop <= TOP_SLACK) state.unseenNew = false;
}

for (const m of MODES) $(`mode-${m}`).onclick = () => choose(m);
$("close").onclick = $("close-right").onclick = closeOpened;
// The (i) panel covers the photo, so a tap anywhere else only closes it.
document.addEventListener(
  "pointerdown",
  (e) => {
    if ($("details").hidden || $("details").contains(e.target) || $("info-toggle").contains(e.target)) return;
    setDetails(false);
    if (scroller.contains(e.target)) dismissing = true;
  },
  true,
);
$("rotate").onclick = () => {
  state.autoRotate = !state.autoRotate;
  store("autorotate", state.autoRotate ? "1" : "0");
  renderView();
};
window.addEventListener("popstate", closeOpened);
window.addEventListener("resize", () => {
  const wasSingle = state.mode === "single";
  applyMode();
  // A window narrowed while a photo is on screen keeps showing that photo instead of dropping to the grid.
  if (wasSingle && state.mode === "grid" && state.current !== null) openFromGrid(state.current);
});
grid.addEventListener("scroll", () => {
  const behind = grid.scrollTop > TOP_SLACK;
  if (!behind) state.unseenNew = false;
  if (behind !== ($("live").dataset.state !== "live")) renderChrome();
});

const local = (e) => {
  const r = scroller.getBoundingClientRect();
  return [e.clientX - r.left, e.clientY - r.top];
};

scroller.addEventListener(
  "wheel",
  (e) => {
    e.preventDefault();
    const d = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1);
    // Trackpad pinch arrives as ctrl+wheel with small deltas, so it gets a larger gain.
    const gain = e.ctrlKey ? 0.01 : 0.0015;
    zoomTo(view.scale * Math.exp(-d * gain), ...local(e));
  },
  { passive: false },
);
