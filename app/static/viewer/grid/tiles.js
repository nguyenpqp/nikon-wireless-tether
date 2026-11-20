function tileList(el, pick) {
  const tiles = new Map();
  const head = spacer();
  const tail = spacer();
  el.append(head, tail);
  let geo = null;
  let anchor = null;
  let fast = false;
  let settle = 0;
  let trail = [{ pos: 0, t: 0 }];

  const pos = () => (geo.vertical ? el.scrollTop : el.scrollLeft);
  const setPos = (v) => (geo.vertical ? (el.scrollTop = v) : (el.scrollLeft = v));
  const span = () => (geo.vertical ? el.clientHeight : el.clientWidth);
  const lineStart = (v) => geo.start + Math.floor(v / geo.lanes) * geo.step;
  const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);

  function measure() {
    const cs = getComputedStyle(el);
    if (cs.display === "none" || seq.count() === 0) return null;
    const vertical = cs.display === "grid";
    let probe = tiles.values().next().value;
    if (!probe) {
      probe = tile(seq.newest());
      tiles.set(seq.newest(), probe);
      el.insertBefore(probe, tail);
    }
    const box = probe.getBoundingClientRect();
    const gap = parseFloat(vertical ? cs.rowGap : cs.columnGap) || 0;
    return {
      vertical,
      lanes: vertical ? cs.gridTemplateColumns.split(" ").length : 1,
      step: (vertical ? box.height : box.width) + gap,
      gap,
      start: parseFloat(vertical ? cs.paddingTop : cs.paddingLeft),
    };
  }

  function tile(i) {
    const p = state.photos[i];
    const b = document.createElement("button");
    b.className = "thumb";
    const t = document.createElement("img");
    t.decoding = "async";
    t.draggable = false;
    const name = document.createElement("span");
    name.className = "name";
    name.textContent = p ? p.name.replace(/\.[^.]*$/, "") : " ";
    b.append(t, name);
    if (p) {
      b.title = p.name;
      t.dataset.src = thumbUrl(p);
      if (downloaded.has(downloadKey(p))) b.classList.add("got");
      const heart = document.createElement("span");
      heart.className = "thumb-heart";
      heart.setAttribute("aria-hidden", "true");
      b.append(heart);
    } else b.dataset.placeholder = "";
    paint(b, i);
    b.onclick = (e) => pick(i, e);
    return b;
  }

  function paint(b, i) {
    b.classList.toggle("sel", i === state.current);
    b.classList.toggle("picked", sel.picked.has(i));
    b.classList.toggle("liked", isLiked(state.photos[i]));
    if (sel.on) b.setAttribute("aria-pressed", String(sel.picked.has(i)));
    else b.removeAttribute("aria-pressed");
  }

  function drop(b) {
    const t = b.firstChild;
    if (thumbs.active.delete(t)) t.removeAttribute("src");
    b.remove();
  }

  function stretch(s, lines) {
    s.hidden = lines === 0;
    const px = `${lines * geo.step - geo.gap}px`;
    s.style.height = geo.vertical ? px : "";
    s.style.width = geo.vertical ? "" : px;
  }

  function render(measured = measure()) {
    // measure() has nothing to lay out then, while tiles of photos the filter now hides would stay.
    if (seq.count() === 0) return reset();
    geo = measured;
    if (!geo) return;
    const n = seq.count();
    const lanes = geo.lanes;
    const lines = Math.ceil(n / lanes);
    const p = pos();
    const s = span();
    const extra = Math.ceil(s / geo.step);
    const shownFrom = Math.floor((p - geo.start) / geo.step);
    const shownTo = Math.ceil((p + s - geo.start) / geo.step);
    const first = clamp(shownFrom - extra, 0, lines);
    const end = clamp(shownTo + extra, 0, lines);
    const from = first * lanes;
    const to = Math.min(n, end * lanes);
    const gone = new Set();
    for (const [i, b] of tiles) {
      const k = seq.pos(i);
      const v = n - 1 - k;
      if (k < 0 || v < from || v >= to || (b.dataset.placeholder !== undefined && state.photos[i])) {
        gone.add(b);
        tiles.delete(i);
      }
    }
    let ref = head.nextSibling;
    for (let v = from; v < to; v++) {
      while (gone.has(ref)) ref = ref.nextSibling;
      const i = seq.at(n - 1 - v);
      let b = tiles.get(i);
      if (!b) tiles.set(i, (b = tile(i)));
      if (b === ref) ref = ref.nextSibling;
      else el.insertBefore(b, ref);
    }
    stretch(head, first);
    stretch(tail, lines - end);
    // Removing the focused tile lays the list out at once, so before the spacers grow it would clamp the scroll.
    for (const b of gone) drop(b);
    if (fast) return;
    // The scroll position can still be past the end of a list that just shrank, where the last line is not full.
    const visFrom = Math.min(to, clamp(shownFrom, first, end) * lanes);
    const visTo = Math.min(to, clamp(shownTo, first, end) * lanes);
    const order = [];
    for (let v = visFrom; v < visTo; v++) order.push(v);
    for (let v = visTo; v < to; v++) order.push(v);
    for (let v = visFrom - 1; v >= from; v--) order.push(v);
    const imgs = [];
    for (const v of order) {
      const i = seq.at(n - 1 - v);
      const t = tiles.get(i).firstChild;
      if (!state.photos[i]) need(i);
      else if (!t.src) imgs.push(t);
    }
    wantThumbs(imgs);
  }

  function anchorNow() {
    geo = measure();
    if (!geo) return null;
    const p = pos();
    if (p <= TOP_SLACK) {
      anchor = null;
      return { top: true };
    }
    // Stamped in the other order, the photo at this offset is another one.
    if (anchor?.pos !== p || anchor.filter !== likes.filter) {
      const v = Math.max(0, Math.floor((p - geo.start) / geo.step)) * geo.lanes;
      anchor = { index: seq.at(seq.count() - 1 - v), offset: lineStart(v) - p, filter: likes.filter };
    }
    return anchor;
  }

  function restore(a) {
    if (a && !a.top && seq.count() > 0) {
      render();
      setPos(lineStart(seq.count() - 1 - seq.rank(a.index)) - a.offset);
      a.pos = pos();
    }
    render();
  }

  function reveal(i, center) {
    geo = measure();
    if (!geo) return;
    const a = lineStart(seq.count() - 1 - seq.rank(i));
    const b = a + geo.step - geo.gap;
    const p = pos();
    const s = span();
    if (center) {
      if (b <= p || a >= p + s) setPos((a + b - s) / 2);
    } else if (a < p) setPos(a);
    else if (b > p + s) setPos(b - s);
    render();
  }

  function reset() {
    for (const b of tiles.values()) drop(b);
    tiles.clear();
    anchor = geo = null;
    head.hidden = tail.hidden = true;
  }

  el.addEventListener(
    "scroll",
    () => {
      const measured = measure();
      if (!measured) return;
      geo = measured;
      const now = performance.now();
      const p = pos();
      // Over a window, since one scroll event to the next can be a frame or two apart and their speeds jump.
      const before = trail.at(-1);
      // After a pause the list sat still where the last event left it, and this movement began at most a window ago.
      if (now - before.t > SPEED_WINDOW_MS) trail = [{ pos: before.pos, t: now - SPEED_WINDOW_MS }];
      trail.push({ pos: p, t: now });
      while (now - trail[1].t >= SPEED_WINDOW_MS) trail.shift();
      const speed = Math.abs(p - trail[0].pos) / (now - trail[0].t);
      const limit = (2 * span()) / 1000;
      if (speed > limit) fast = true;
      else if (speed < limit / 2) fast = false;
      clearTimeout(settle);
      if (fast)
        settle = setTimeout(() => {
          fast = false;
          render();
        }, 150);
      render(measured);
    },
    { passive: true },
  );
  new ResizeObserver(() => render()).observe(el);

  return {
    render,
    reveal,
    restore,
    reset,
    anchor: anchorNow,
    mark: () => {
      for (const [i, b] of tiles) paint(b, i);
    },
    remap: (moved) => {
      const kept = [...tiles];
      tiles.clear();
      anchor = null;
      for (const [i, b] of kept) {
        const j = moved(i);
        if (j === null) drop(b);
        else {
          b.onclick = (e) => pick(j, e);
          tiles.set(j, b);
        }
      }
    },
    tile: (i) => tiles.get(i),
    indexOf: (b) => [...tiles].find(([, t]) => t === b)?.[0] ?? null,
    lanes: () => (geo = measure())?.lanes ?? 1,
    shown: () => [...tiles.keys()],
    rebuild: (i) => {
      const b = tiles.get(i);
      if (!b) return;
      tiles.delete(i);
      drop(b);
      render();
    },
  };
}

function spacer() {
  const s = document.createElement("div");
  s.className = "spacer";
  s.hidden = true;
  return s;
}

// The tile is itself a button, so its heart is a span in it; the keyboard likes from the opened photo's bar instead.
const onHeart = (e) => e.target.closest(".thumb-heart");
const gridList = tileList(grid, (i, e) => (onHeart(e) ? toggleLike(state.photos[i]) : sel.on ? pickTile(i, e.shiftKey) : openFromGrid(i)));
const stripList = tileList($("strip"), (i, e) => (onHeart(e) ? toggleLike(state.photos[i]) : select(i)));
// A mouse down would focus the tile, and the arrow keys start from the focused tile.
for (const el of [grid, $("strip")]) el.addEventListener("mousedown", (e) => onHeart(e) && e.preventDefault());
const lists = [gridList, stripList];
