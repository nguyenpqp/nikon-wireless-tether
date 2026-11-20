let chipTimer = 0;
let chip = false;
let loadError = false;
function showNote() {
  const text = chip && (isZoomed() ? `${Math.round((view.scale / oneToOne()) * 100)}%` : "Vừa màn hình");
  const note = $("note");
  // Left in place when it goes, so the words fade out with the pill.
  if (text || loadError) note.textContent = text || "Không tải được ảnh gốc";
  note.classList.toggle("error", !text && loadError);
  note.classList.toggle("on", !!text || loadError);
}

function showChip(ms) {
  chip = true;
  showNote();
  clearTimeout(chipTimer);
  chipTimer = setTimeout(() => {
    chip = false;
    showNote();
  }, ms);
}

let saveHintTimer = 0;
function showSaveHint() {
  const full = img.classList.contains("full");
  if (loadError && !full) return hideSaveHint();
  const overlay = $("save-hint");
  overlay.textContent = full ? "Nhấn giữ ảnh để lưu" : "Đợi ảnh nét…";
  overlay.hidden = false;
  clearTimeout(saveHintTimer);
  // Elsewhere the overlay stands for a download still to come, so it stays until that starts.
  if (IOS) saveHintTimer = setTimeout(hideSaveHint, 4000);
}

function hideSaveHint() {
  $("save-hint").hidden = true;
}

function downloadOnceFull() {
  hideSaveHint();
  $("download").click();
}

// Only on iOS is the overlay a mere hint; elsewhere a download still to come keeps it, until stepping away or closing cancels that.
document.addEventListener("pointerdown", () => showing?.whenFull === downloadOnceFull || hideSaveHint(), true);

function toggleZoom(x, y) {
  if (isZoomed()) glide(view.fit, x, y);
  else glide(oneToOne(), x, y);
}

const LIVE_LABELS = { live: "Đang ở ảnh mới nhất", behind: "Về ảnh mới nhất", unseen: "Có ảnh mới, bấm để xem" };

function labelButton(b, text) {
  b.title = text;
  b.setAttribute("aria-label", text);
}

function renderChrome() {
  const n = state.total;
  const shown = seq.count();
  const idx = state.current;
  const isLive = idx === seq.newest();
  const inGrid = viewName() === "grid";
  $("empty").hidden = n > 0;
  $("no-likes").hidden = !likes.filter || shown > 0 || n === 0 || !lookupSettled() || (idx !== null && !inGrid);
  $("count").textContent = likes.filter ? `${shown} ảnh đã thích` : n ? `${n} ảnh` : "";
  $("liked-only").hidden = !likes.filter && (n === 0 || likes.names.size === 0);
  $("liked-only").setAttribute("aria-pressed", String(likes.filter));
  const behind = inGrid ? grid.scrollTop > TOP_SLACK : shown > 0 && !isLive;
  // A photo that arrived while filtered is not liked, so it shows up once the filter is off.
  const live = !behind ? "live" : state.unseenNew && !likes.filter ? "unseen" : "behind";
  for (const b of [$("live"), $("live-lb")]) {
    b.dataset.state = live;
    b.disabled = live === "live";
    labelButton(b, LIVE_LABELS[live]);
  }
  const blank = n === 0 || (shown === 0 && idx === null);
  $("bar").classList.toggle("blank", blank);
  if (blank) $("details").hidden = true;
  else if ($("info-toggle").getAttribute("aria-expanded") === "true") $("details").hidden = false;
  const p = idx === null ? null : state.photos[idx];
  if (p) renderInfo(p);
  renderCameraStatus();
  askLiked();
}

const ymd = (d) => [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((v) => String(v).padStart(2, "0")).join("-");

function renderInfo(p) {
  const info = p.details ?? {};
  const e = info.exif ?? {};
  const d = new Date(p.received_at * 1000);
  const time = `${ymd(d)} · ${d.toLocaleTimeString("vi-VN")}`;
  $("filename").textContent = p.name;
  $("filename").title = p.name;
  $("time").textContent = time;
  renderDownload(p);
  const liked = isLiked(p);
  $("like").setAttribute("aria-pressed", String(liked));
  labelButton($("like"), liked ? "Bỏ thích" : "Thích");
  const exposure = $("exposure");
  exposure.replaceChildren();
  for (const v of [e.shutter, e.aperture, e.iso ? `ISO ${e.iso}` : null, e.focal_length]) {
    if (!v) continue;
    const s = document.createElement("span");
    s.textContent = v;
    exposure.append(s);
  }
  const size = info.width && info.height ? `${info.width}×${info.height}` : null;
  const mb = `${(p.bytes / 1048576).toFixed(1)} MB`;
  const lines = [[e.model, e.lens], [size, mb, time]].map((parts) => {
    const d = document.createElement("div");
    d.textContent = parts.filter(Boolean).join(" · ");
    return d;
  });
  $("meta").replaceChildren(...lines);
}

const DOWNLOAD_LABELS = { new: "Tải ảnh về", done: "Đã tải, bấm để tải lại", armed: "Bấm lần nữa để tải lại" };
let armTimer = 0;
function setDownloadState(value) {
  const a = $("download");
  a.dataset.state = value;
  labelButton(a, DOWNLOAD_LABELS[value]);
}

function renderDownload(p) {
  const a = $("download");
  // renderChrome runs on every new photo, which must not cancel a re-download the user has armed.
  if (a.dataset.state === "armed" && a.download === p.name) return;
  a.href = fullUrl(p);
  a.download = p.name;
  clearTimeout(armTimer);
  setDownloadState(downloaded.has(downloadKey(p)) ? "done" : "new");
}

// The browser's own Save image would keep a thumbnail or the preview; only the shown original may be saved that way.
document.addEventListener("contextmenu", (e) => {
  if (e.target instanceof HTMLImageElement && !(e.target === img && img.classList.contains("full"))) e.preventDefault();
});

$("download").onclick = (e) => {
  const p = state.photos[state.current];
  if (!p) return e.preventDefault();
  clearTimeout(armTimer);
  if ($("download").dataset.state === "done") {
    e.preventDefault();
    setDownloadState("armed");
    armTimer = setTimeout(() => setDownloadState("done"), 3000);
    return;
  }
  // Safari puts a downloaded file in Files, not Photos; only the image's long-press menu reaches Photos, and it saves what is on screen.
  // Another phone downloads the original the view loads instead of fetching the same 5 MB beside it.
  if (IOS || (TOUCH && !img.classList.contains("full") && !loadError)) {
    e.preventDefault();
    if (showing) {
      showing.whenFull = IOS ? showSaveHint : downloadOnceFull;
      loadFull(showing);
    }
    showSaveHint();
    return;
  }
  downloaded.add(downloadKey(p));
  for (const list of lists) list.tile(state.current)?.classList.add("got");
  setDownloadState("done");
};

function setDetails(open) {
  $("details").hidden = !open;
  $("info-toggle").setAttribute("aria-expanded", String(open));
  store("details", open ? "1" : "0");
}

$("info-toggle").onclick = () => setDetails($("details").hidden);
