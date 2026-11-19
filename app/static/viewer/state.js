const $ = (id) => document.getElementById(id);
const stage = $("stage");
const frame = $("frame");
const scroller = $("scroller");
const img = $("photo");
const grid = $("grid");
// iPadOS Safari reports itself as a Mac, so only its touch points tell it apart.
const IOS = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
document.body.classList.toggle("ios", IOS);
const TOUCH = IOS || matchMedia("(pointer: coarse)").matches;
document.body.classList.toggle("touch", TOUCH);

function stored(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function store(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {}
}

// A page cannot see the device's files, so this browser remembers what it downloaded.
const DOWNLOADED = "nikon-tether.downloaded";
const DOWNLOADED_KEPT = 5000;
const downloadKey = (p) => `${p.name}|${p.received_at}`;
const downloaded = new Set(
  (() => {
    try {
      const list = JSON.parse(stored(DOWNLOADED));
      return Array.isArray(list) ? list : [];
    } catch {
      return [];
    }
  })(),
);

const MODES = ["single", "grid"];
const state = {
  epoch: null,
  total: 0,
  photos: [],
  current: null,
  unseenNew: false,
  // What the user picked with the toggle; null means the default for this device applies.
  preferred: MODES.includes(stored("mode")) ? stored("mode") : null,
  // From /api/folder: true when this page runs on the PC itself. null until the first answer.
  local: null,
  // The mode on screen, always the last result of effectiveMode(). null until it can be decided.
  mode: null,
  openedFromGrid: false,
  autoRotate: stored("autorotate") !== "0",
};

// Below 720px wide the full header's buttons overlap, so the page takes the phone layout there too.
const cramped = () => Math.min(window.innerWidth, window.innerHeight) < 600 || window.innerWidth <= 720;

function effectiveMode() {
  if (cramped()) return "grid";
  if (state.preferred) return state.preferred;
  return state.local === null ? null : state.local ? "single" : "grid";
}

const viewName = () => (state.mode !== "grid" ? "single" : state.openedFromGrid ? "opened" : "grid");

// scale is CSS px per image px, x/y is the top-left corner of the image as drawn inside the scroller, w/h the image's size.
// cw/ch is the scroller size the view was last fitted to, rotated whether the image is drawn turned a quarter clockwise.
const view = { scale: 1, fit: 1, x: 0, y: 0, w: 0, h: 0, cw: 0, ch: 0, rotated: false };
const drawn = () => (view.rotated ? [view.h, view.w] : [view.w, view.h]);
// Indexes in state.epoch, like state.current, so a delete renumbers them the same way.
const sel = { on: false, picked: new Set(), last: null };
// 100% means one image pixel per device pixel, as the camera's own 1:1 view does.
const oneToOne = () => 1 / (window.devicePixelRatio || 1);
const isZoomed = () => view.scale > view.fit;
const fitScale = (cw, ch) => Math.min(cw / view.w, ch / view.h, oneToOne());
