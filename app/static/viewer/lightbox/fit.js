// Until its details arrive a photo is taken to be larger than the screen, as a camera's are, so it already fills the frame.
function guessSize(w, h) {
  const k = (Math.max(screen.width, screen.height) * (window.devicePixelRatio || 1)) / Math.max(w, h);
  setSize(w * k, h * k);
}

function setSize(w, h) {
  view.w = w;
  view.h = h;
  img.style.width = `${w}px`;
  img.style.height = `${h}px`;
  refit(true);
}

function refit(reset) {
  const cw = scroller.clientWidth;
  const ch = scroller.clientHeight;
  if (!view.w || !view.h || !cw || !ch) return;
  const upright = fitScale(cw, ch);
  const turned = fitScale(ch, cw);
  // A turn that gains less than a tenth is not worth turning the head for, so a nearly square photo never turns.
  const rotated = TOUCH && state.autoRotate && turned > 1.1 * upright;
  if (rotated !== view.rotated) {
    view.rotated = rotated;
    reset = true;
  }
  const wasZoomed = isZoomed();
  if (wasZoomed && !reset && view.cw) {
    view.x += (cw - view.cw) / 2;
    view.y += (ch - view.ch) / 2;
  }
  view.cw = cw;
  view.ch = ch;
  view.fit = view.rotated ? turned : upright;
  if (reset || !wasZoomed) view.scale = view.fit;
  apply();
}

function apply() {
  view.scale = clampScale(view.scale);
  const [dw, dh] = drawn();
  view.x = clampAxis(view.x, dw * view.scale, scroller.clientWidth);
  view.y = clampAxis(view.y, dh * view.scale, scroller.clientHeight);
  // Turned, the photo's top goes to the screen's right edge, as a camera shows a shot held sideways: upright once the device turns counter-clockwise.
  img.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.scale})${view.rotated ? ` translateX(${view.h}px) rotate(90deg)` : ""}`;
  if (moving?.dissolve) peek.style.transform = img.style.transform;
  scroller.classList.toggle("zoomed", isZoomed());
  wantFull();
}

const clampScale = (s) => Math.min(Math.max(s, view.fit), Math.max(view.fit, 4 * oneToOne()));

function clampAxis(pos, size, room) {
  if (size <= room) return (room - size) / 2;
  return Math.min(0, Math.max(room - size, pos));
}

// Zooms to scale s so that the image point under (fromX, fromY) lands at (x, y), in scroller coordinates.
function zoomTo(s, x, y, fromX = x, fromY = y) {
  if (state.current === null || !view.w) return;
  if (!moving?.dissolve) cut();
  const target = clampScale(s);
  view.x = x - ((fromX - view.x) / view.scale) * target;
  view.y = y - ((fromY - view.y) / view.scale) * target;
  view.scale = target;
  apply();
  showChip(1500);
}

// A tap or a key zooms in one go, so the photo grows there instead of jumping; pinch and wheel already follow the hand.
function glide(s, x, y) {
  const from = getComputedStyle(img).transform;
  zoomTo(s, x, y);
  if (!calm() && from !== getComputedStyle(img).transform) run([tween(img, { transform: [from, img.style.transform] })]);
}

const zoomAtCenter = (s) => glide(s, scroller.clientWidth / 2, scroller.clientHeight / 2);
