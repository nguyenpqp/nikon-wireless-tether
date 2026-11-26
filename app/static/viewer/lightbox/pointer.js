const onPhoto = (x, y) => {
  const [dw, dh] = drawn();
  return x >= view.x && x <= view.x + dw * view.scale && y >= view.y && y <= view.y + dh * view.scale;
};
const pointers = new Map();
let press = null;
let dismissing = false;
let lastTap = null;
function dropTap() {
  if (!lastTap) return;
  clearTimeout(lastTap.timer);
  lastTap.dropped = true;
  lastTap = null;
}

scroller.addEventListener("pointerdown", (e) => {
  if (e.pointerType === "mouse" && e.button !== 0) return;
  // apply() carries the fading copy along, so a dissolve outlives a press, a drag and a pinch.
  if (!moving?.dissolve) cut();
  scroller.setPointerCapture(e.pointerId);
  pointers.set(e.pointerId, local(e));
  if (pointers.size === 1) press = { at: local(e), t: e.timeStamp, moved: false, pinched: false, zoomed: isZoomed(), dismissed: dismissing, axis: null, trail: [[...local(e), e.timeStamp]] };
  else {
    press.moved = press.pinched = true;
    dropTap();
    press.axis = null;
  }
  dismissing = false;
  hover(null);
});
scroller.addEventListener("pointermove", (e) => {
  const prev = pointers.get(e.pointerId);
  if (!prev) {
    if (e.pointerType === "mouse" && !pointers.size) hover((hoverX = local(e)[0]), { flash: true });
    return;
  }
  const cur = local(e);
  if (e.pointerType === "mouse") hoverX = cur[0];
  if (pointers.size === 1) {
    const dx = cur[0] - press.at[0];
    const dy = cur[1] - press.at[1];
    if (!press.moved && Math.hypot(dx, dy) > (press.zoomed ? 6 : 10)) {
      press.moved = true;
      dropTap();
      // The first few pixels pick the axis for the whole drag, so a diagonal swipe either steps or closes, never both.
      if (!press.zoomed && !press.dismissed) press.axis = Math.abs(dx) >= Math.abs(dy) ? "x" : e.pointerType === "mouse" ? null : "y";
      if (press.zoomed) scroller.classList.add("dragging");
    }
    press.trail.push([...cur, e.timeStamp]);
    while (press.trail.length > 2 && e.timeStamp - press.trail[0][2] > 100) press.trail.shift();
    if (press.moved && !press.axis) {
      view.x += cur[0] - prev[0];
      view.y += cur[1] - prev[1];
      apply();
    }
  } else if (pointers.size === 2) {
    const other = [...pointers].find(([id]) => id !== e.pointerId)[1];
    const mid = (a) => [(a[0] + other[0]) / 2, (a[1] + other[1]) / 2];
    const dist = (a) => Math.hypot(a[0] - other[0], a[1] - other[1]) || 1;
    zoomTo((view.scale * dist(cur)) / dist(prev), ...mid(cur), ...mid(prev));
  }
  pointers.set(e.pointerId, cur);
});
scroller.addEventListener("pointerleave", (e) => {
  if (e.pointerType === "mouse") hover((hoverX = null));
});
const endPointer = (e) => {
  const due = lastTap?.due && lastTap;
  endPress(e);
  if (!pointers.size) hover(hoverX);
  if (!due || pointers.size) return;
  if (!due.dropped && e.type === "pointerup") due.due();
  else if (lastTap === due) lastTap = null;
};
const endPress = (e) => {
  const last = pointers.get(e.pointerId);
  if (!pointers.delete(e.pointerId) || pointers.size > 0) return;
  // After a release has started its step, which the held swap then waits for.
  queueMicrotask(swapWhenStill);
  scroller.classList.remove("dragging");
  const [x, y] = press.at;
  const up = e.type === "pointerup";
  if (press.axis) {
    if (!up) return;
    const [x0, y0, t0] = press.trail[0];
    // Over 40 ms without a move before release counts as stopped, as in Android's VelocityTracker, so a held drag settles.
    const dt = e.timeStamp - press.trail.at(-1)[2] > 40 ? Infinity : Math.max(1, e.timeStamp - t0);
    if (press.axis === "x") releaseX(last[0] - x, (last[0] - x0) / dt);
    else releaseY(last[1] - y, (last[1] - y0) / dt);
    return;
  }
  if (!up || press.dismissed || press.moved) return;
  // A long-press is how iOS saves the photo, so it never steps or counts toward a double tap.
  if (e.timeStamp - press.t > 500) return;
  // A double tap is detected here for mouse and touch alike, because touch browsers do not reliably send dblclick.
  if (lastTap && e.timeStamp - lastTap.t < DOUBLE_TAP_MS && Math.hypot(x - lastTap.x, y - lastTap.y) < 30 && onPhoto(x, y)) {
    clearTimeout(lastTap.timer);
    lastTap = null;
    return toggleZoom(x, y);
  }
  const tap = (lastTap = { x, y, t: e.timeStamp, timer: 0 });
  // Kept where a single tap does nothing (zoomed in, or the middle half), so that a second one zooms.
  const side = sideOf(x);
  if (press.zoomed || !side) return;
  // A step that comes due while a finger is down waits for it to lift, so a press that becomes a swipe or a pinch never also steps.
  const go = () => {
    if (pointers.size) return void (tap.due = go);
    if (lastTap === tap) lastTap = null;
    slide(side);
  };
  // On the photo a second tap may follow and zoom, so the step waits it out; beside the photo it steps at once.
  if (onPhoto(x, y)) tap.timer = setTimeout(go, DOUBLE_TAP_MS);
  else go();
};
scroller.addEventListener("pointerup", endPointer);
scroller.addEventListener("pointercancel", endPointer);

new ResizeObserver(() => refit(false)).observe(scroller);
