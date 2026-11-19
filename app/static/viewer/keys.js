document.addEventListener("keydown", (e) => {
  if (document.querySelector("dialog[open]")) return;
  if (pointers.size) return;
  const plain = !e.ctrlKey && !e.metaKey && !e.altKey;
  if (plain && e.key === "g" && !cramped()) return choose(state.mode === "grid" ? "single" : "grid");
  if (viewName() === "grid") {
    if (GRID_MOVES[e.key] && plain && state.total) {
      e.preventDefault();
      moveGridFocus(GRID_MOVES[e.key]);
    } else if (sel.on && e.key === "Escape") setSelecting(false);
    else if (sel.on && DELETE_KEYS.has(e.key)) $("select-delete").click();
    return;
  }
  if (admin.on && DELETE_KEYS.has(e.key)) return $("delete").click();
  if (e.key === "Escape") {
    if (!$("details").hidden) setDetails(false);
    else if (viewName() === "opened" && !isZoomed()) closeOpened();
    else zoomAtCenter(view.fit);
  }
  // The list shows newest first, so Left and Up move toward newer photos.
  else if (e.key === "ArrowLeft") slide(-1, { quick: e.repeat });
  else if (e.key === "ArrowRight") slide(1, { quick: e.repeat });
  else if (e.key === "ArrowUp") slide(-stripRow(), { quick: e.repeat });
  else if (e.key === "ArrowDown") slide(stripRow(), { quick: e.repeat });
  else if (e.key === "End") goLive();
  else if (!plain) return;
  else if (e.key === "+" || e.key === "=") zoomAtCenter(view.scale * 1.25);
  else if (e.key === "-") zoomAtCenter(view.scale / 1.25);
  else if (e.key === "0") zoomAtCenter(view.fit);
  else if (e.key === "1") zoomAtCenter(oneToOne());
  else if (e.key === "i" && state.current !== null) setDetails($("details").hidden);
});

// The grid shows newest first, left to right, so moving right or down goes to older photos (lower indexes).
const GRID_MOVES = { ArrowRight: () => -1, ArrowLeft: () => 1, ArrowDown: () => -gridList.lanes(), ArrowUp: () => gridList.lanes() };

function moveGridFocus(delta) {
  const from = gridList.indexOf(document.activeElement) ?? state.current;
  const i = from === null ? state.total - 1 : Math.min(state.total - 1, Math.max(0, from + delta()));
  gridList.reveal(i, false);
  gridList.tile(i)?.focus({ preventScroll: true });
}
