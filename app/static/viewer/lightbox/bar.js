let chipTimer = 0;
let chip = null;
let loadError = false;
function chipText() {
  if (chip === "zoom") return isZoomed() ? `${Math.round((view.scale / oneToOne()) * 100)}%` : "Vừa màn hình";
  if (img.classList.contains("full")) return "Nhấn giữ ảnh, chọn Thêm vào Ảnh";
  return loadError ? null : "Đợi ảnh nét rồi nhấn giữ ảnh";
}

function showNote() {
  const text = chip && chipText();
  $("note").textContent = text || (loadError ? "Không tải được ảnh gốc" : "");
  $("note").classList.toggle("error", !text && loadError);
  $("title").classList.toggle("noted", !!text || loadError);
}

function showChip(kind, ms) {
  chip = kind;
  showNote();
  clearTimeout(chipTimer);
  chipTimer = setTimeout(() => {
    chip = null;
    showNote();
  }, ms);
}

function toggleZoom(x, y) {
  if (isZoomed()) zoomTo(view.fit, x, y);
  else zoomTo(oneToOne(), x, y);
}

const LIVE_LABELS = { live: "Đang ở ảnh mới nhất", behind: "Về ảnh mới nhất", unseen: "Có ảnh mới, bấm để xem" };

function labelButton(b, text) {
  b.title = text;
  b.setAttribute("aria-label", text);
}

function renderChrome() {
  const n = state.total;
  const idx = state.current;
  const isLive = idx === n - 1;
  const inGrid = viewName() === "grid";
  $("empty").hidden = n > 0;
  $("count").textContent = n ? `${n} ảnh` : "";
  const behind = inGrid ? grid.scrollTop > TOP_SLACK : n > 0 && !isLive;
  const live = !behind ? "live" : state.unseenNew ? "unseen" : "behind";
  for (const b of [$("live"), $("live-lb")]) {
    b.dataset.state = live;
    b.disabled = live === "live";
    labelButton(b, LIVE_LABELS[live]);
  }
  $("bar").classList.toggle("blank", n === 0);
  if (n === 0) $("details").hidden = true;
  else if ($("info-toggle").getAttribute("aria-expanded") === "true") $("details").hidden = false;
  const p = idx === null ? null : state.photos[idx];
  if (p) renderInfo(p);
  renderCameraStatus();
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
  setDownloadState(!IOS && downloaded.has(downloadKey(p)) ? "done" : "new");
}

// The browser's own Save image would keep a thumbnail or the preview; only the shown original may be saved that way.
document.addEventListener("contextmenu", (e) => {
  if (e.target instanceof HTMLImageElement && !(e.target === img && img.classList.contains("full"))) e.preventDefault();
});

$("download").onclick = (e) => {
  const p = state.photos[state.current];
  if (!p) return e.preventDefault();
  // Safari puts a downloaded file in Files, not Photos; only the image's long-press menu reaches Photos, and it saves what is on screen.
  if (IOS) {
    e.preventDefault();
    if (showing) {
      showing.saveHint = true;
      loadFull(showing);
    }
    showChip("save", 4000);
    return;
  }
  clearTimeout(armTimer);
  if ($("download").dataset.state === "done") {
    e.preventDefault();
    setDownloadState("armed");
    armTimer = setTimeout(() => setDownloadState("done"), 3000);
    return;
  }
  downloaded.add(downloadKey(p));
  for (const old of downloaded) {
    if (downloaded.size <= DOWNLOADED_KEPT) break;
    downloaded.delete(old);
  }
  store(DOWNLOADED, JSON.stringify([...downloaded]));
  for (const list of lists) list.tile(state.current)?.classList.add("got");
  setDownloadState("done");
};

function setDetails(open) {
  $("details").hidden = !open;
  $("info-toggle").setAttribute("aria-expanded", String(open));
  store("details", open ? "1" : "0");
}

$("info-toggle").onclick = () => setDetails($("details").hidden);
