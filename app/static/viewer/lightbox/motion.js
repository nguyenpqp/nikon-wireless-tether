const MOTION_MS = 220;
const EASE = "cubic-bezier(0.2, 0, 0, 1)";
const DOUBLE_TAP_MS = 300;
// A cached original not on screen by then is likely downloading again, which its thumbnail and preview cover better than a frozen photo.
const HOLD_MS = 700;
const peek = $("peek");
const ghost = $("ghost");
const hints = { [-1]: $("hint-prev"), [1]: $("hint-next") };
const calmQuery = matchMedia("(prefers-reduced-motion: reduce)");
const calm = () => calmQuery.matches;
const tween = (el, keyframes) => el.animate(keyframes, { duration: MOTION_MS, easing: EASE });
// The outer thirds step; a tap in the middle third only counts toward a double tap.
const sideOf = (x) => (x < scroller.clientWidth / 3 ? -1 : x > (scroller.clientWidth * 2) / 3 ? 1 : 0);

// The slide, open or close on screen. Each element already holds its end state, so cutting it short only drops the animations.
let moving = null;
function run(anims, done) {
  cut();
  if (!anims.length) return done?.();
  const m = (moving = { anims, done });
  Promise.all(anims.map((a) => a.finished)).then(() => moving === m && cut(), () => {});
}

function cut() {
  const m = moving;
  if (!m) return;
  moving = null;
  clearTimeout(m.held);
  for (const a of m.anims) a.cancel();
  m.done?.();
  // After the caller has had its chance to start the next effect, which the swap would then wait for.
  queueMicrotask(swapWhenStill);
}

function hidePeek() {
  peek.hidden = true;
  peek.removeAttribute("src");
  peek.style.opacity = "";
}

function slide(by, { quick = false } = {}) {
  if (!canStep(by)) return;
  flashHint(Math.sign(by));
  flipTo(target(by), { quick });
}

// Only the leaving photo fades, on top, so the grid under the lightbox never shows through both.
function flipTo(i, { quick = false, previewFirst = false } = {}) {
  // A photo still held behind the one leaving was never on screen, so a step from it does not slide.
  const held = moving?.held;
  cut();
  const flipping = held || performance.now() - shownAt < MOTION_MS;
  const hold = !quick && !flipping && !img.hidden && view.w && state.photos[i] && (i !== state.current || !showing);
  if (hold) cover(img.src);
  select(i, { previewFirst });
  if (hold && view.w) holdPeek();
  else hidePeek();
}

function cover(src) {
  peek.src = src;
  peek.style.width = img.style.width;
  peek.style.height = img.style.height;
  peek.style.transform = img.style.transform;
  peek.hidden = false;
}

// The copy on screen fades out on top of the sharper one, which never moves.
function dissolve(from) {
  if (calm() || img.hidden || img.style.visibility || !view.w || !from) return;
  cover(from);
  // Slower and even, since a blurred copy that mostly vanishes in its first frames reads as a jump to the sharp one.
  fadePeek({ duration: 2 * MOTION_MS, easing: "ease-in-out" });
  moving.dissolve = true;
  moving.anims[0].playbackRate = 0;
  resumeAfterPaint(moving.anims[0]);
}

// Firefox and Edge decode a large photo again, at its drawn size, inside the paint that first shows it, so a fade waits out that frame.
const resumeAfterPaint = (fade) => requestAnimationFrame(() => requestAnimationFrame(() => release(fade)));

function release(fade) {
  if (moving?.anims[0] !== fade) return;
  fade.playbackRate = 1;
  // Reduced motion asks for no fade, so the held photo goes at once.
  if (calm()) fade.finish();
}

function fadePeek(timing = { duration: MOTION_MS, easing: EASE }, done = hidePeek) {
  peek.style.opacity = "0";
  run([peek.animate({ opacity: [1, 0] }, timing)], done);
}

// The leaving photo holds until the cache answers, so a cached original replaces it directly, never after its thumbnail.
function holdPeek() {
  img.style.visibility = "hidden";
  fadePeek(undefined, () => {
    img.style.visibility = "";
    hidePeek();
  });
  moving.anims[0].playbackRate = 0;
  moving.held = setTimeout(letGo, HOLD_MS);
}

function letGo({ swapped = false } = {}) {
  if (!moving?.held) return;
  clearTimeout(moving.held);
  moving.held = 0;
  img.style.visibility = "";
  const [fade] = moving.anims;
  if (swapped) resumeAfterPaint(fade);
  else release(fade);
}

function flashHint(side) {
  const h = hints[side];
  h.flash?.cancel();
  h.classList.add("live");
  if (h.classList.contains("held")) return;
  const frames = calm() ? [{ opacity: 0.9 }, { opacity: 0.9 }] : [{ opacity: 0 }, { opacity: 0.9, offset: 0.15 }, { opacity: 0.9, offset: 0.6 }, { opacity: 0 }];
  h.flash = h.animate(frames, { duration: 700, easing: "ease-out" });
  h.flash.onfinish = () => h.classList.contains("held") || h.classList.remove("live");
}

for (const [key, h] of Object.entries(hints)) {
  const side = Number(key);
  let pressed = false;
  h.addEventListener("pointerdown", (e) => {
    e.stopPropagation();
    pressed = true;
  });
  h.addEventListener("pointerup", (e) => {
    if (!pressed) return;
    pressed = false;
    e.stopPropagation();
    if (canStep(side)) slide(side);
    if (!canStep(side)) h.classList.remove("held", "live");
  });
  h.addEventListener("pointerenter", (e) => {
    if (e.pointerType !== "mouse" || !canStep(side) || isZoomed()) return;
    h.flash?.cancel();
    h.classList.add("held", "live");
  });
  h.addEventListener("pointerleave", () => {
    pressed = false;
    h.classList.remove("held", "live");
  });
}

let hoverX = null;
let hoverSide = 0;
function hover(x, { flash = false } = {}) {
  const side = x === null || pointers.size ? 0 : sideOf(x);
  // Zoomed in, a click pans instead of stepping, so neither side can step.
  const ok = side !== 0 && !isZoomed() && canStep(side);
  scroller.classList.toggle("can-step", ok);
  if (flash && ok && side !== hoverSide) flashHint(side);
  hoverSide = ok ? side : 0;
}

const flung = (d, v, far, fast) => Math.abs(d) > far || (Math.abs(v) > fast && Math.sign(v) === Math.sign(d));

function releaseX(dx, v) {
  if (flung(dx, v, scroller.clientWidth * 0.3, 0.4)) slide(dx < 0 ? 1 : -1);
}

function releaseY(dy, v) {
  if (!flung(dy, v, scroller.clientHeight * 0.15, 0.5)) return;
  if (viewName() === "opened") closeOpened();
  else choose("grid");
}

// Where a photo is drawn on screen: its centre, its width along its own x-axis and its turn.
function photoBox() {
  if (img.hidden || !view.w || viewName() === "grid") return null;
  const r = img.getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top + r.height / 2, w: view.w * view.scale, deg: view.rotated ? 90 : 0, round: 0, size: [view.w * view.fit, view.h * view.fit], src: img.src };
}

function tileBox(i) {
  const t = gridList.tile(i)?.firstChild;
  if (!t?.naturalWidth || getComputedStyle(grid).display === "none") return null;
  const r = t.getBoundingClientRect();
  const g = grid.getBoundingClientRect();
  if (r.bottom <= g.top || r.top >= g.bottom) return null;
  const k = Math.min(r.width / t.naturalWidth, r.height / t.naturalHeight);
  const w = t.naturalWidth * k;
  const reachesCorners = w > r.width - 1 && t.naturalHeight * k > r.height - 1;
  const s = getComputedStyle(t.parentNode);
  const round = reachesCorners ? parseFloat(s.borderTopLeftRadius) - parseFloat(s.borderTopWidth) : 0;
  return { x: r.left + r.width / 2, y: r.top + r.height / 2, w, deg: 0, round, src: t.src, img: t };
}

// The photo and its tile live in different layers, so a fixed stand-in makes the trip between them.
const place = (b, w) => `translate(${b.x}px, ${b.y}px) rotate(${b.deg}deg) scale(${b.w / w}) translate(-50%, -50%)`;
function corners(b, w) {
  const r = (b.round * w) / b.w;
  return `${r}px ${r}px 0 0`;
}
function fly(from, to, src, [w, h], fade) {
  ghost.src = src;
  ghost.style.width = `${w}px`;
  ghost.style.height = `${h}px`;
  ghost.style.transform = place(to, w);
  ghost.style.borderRadius = corners(to, w);
  ghost.style.opacity = fade ? "0" : "";
  ghost.hidden = false;
  const flight = [tween(ghost, { transform: [place(from, w), place(to, w)], opacity: [1, fade ? 0 : 1] })];
  // A separate animation, since one that also changed the corners would take the move off the compositor.
  if (from.round || to.round) flight.push(tween(ghost, { borderRadius: [corners(from, w), corners(to, w)] }));
  return flight;
}

function hideGhost() {
  ghost.hidden = true;
  ghost.removeAttribute("src");
}

function outOfTile(from) {
  const to = photoBox();
  if (calm() || !to) return;
  if (!from) return run([tween(frame, { opacity: [0, 1] })]);
  img.style.visibility = "hidden";
  // The photo lands as the copy it opened with, and a sharper copy that arrived in flight dissolves in after.
  run([...fly(from, to, img.src, to.size, false), tween($("bar"), { opacity: [0, 1] })], () => {
    img.style.visibility = "";
    // Firefox decodes a preview again at its drawn size in the paint that first shows the photo, so the landed ghost covers that paint.
    requestAnimationFrame(() => requestAnimationFrame(() => ghost.getAnimations().length || hideGhost()));
  });
}

// Firefox drops a photo's decoded pixels along with its last img, and the flight draws them again, so the photo keeps them until it lands.
let holdPhoto = false;
function intoTile(showGrid) {
  cut();
  dropTap();
  hoverX = null;
  const from = photoBox();
  holdPhoto = !calm() && !!from;
  showGrid();
  holdPhoto = false;
  if (calm() || !from) return;
  const to = tileBox(state.current);
  to?.img.classList.add("backdrop-only");
  run(fly(from, to ?? from, from.src, from.size, !to), () => {
    to?.img.classList.remove("backdrop-only");
    hideGhost();
    if (img.hidden) img.removeAttribute("src");
  });
}
