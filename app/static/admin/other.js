const OTHER_FORM = newForm({
  fields: { http_port: ["f-http-port"], preview_cache_mb: ["f-preview-cache"], thumb_cache_mb: ["f-thumb-cache"] },
  note: $("other-note"),
  save: $("other-save"),
});

function fillOtherForm() {
  const { http_port, preview_cache_mb, thumb_cache_mb } = admin.settings;
  $("v-admin-url").textContent = `http://localhost:${http_port}`;
  fillForm(OTHER_FORM, { "f-http-port": http_port, "f-preview-cache": preview_cache_mb, "f-thumb-cache": thumb_cache_mb });
  renderCacheUsage();
}

const CACHE_BOX = { note: $("cache-note") };
const CACHE_CAPS = { thumbs: "thumb_cache_mb", previews: "preview_cache_mb" };
const BYTES_PER_MB = 1 << 20;
const megabytes = (bytes) => (bytes / BYTES_PER_MB).toLocaleString("vi-VN", { maximumFractionDigits: 1 });

let cacheUsage;

function showCacheUsage(usage) {
  cacheUsage = usage;
  renderCacheUsage();
}

// The cap shown is the saved one, so an unsaved edit does not move the meter.
function renderCacheUsage() {
  for (const [kind, capKey] of Object.entries(CACHE_CAPS)) {
    const row = document.querySelector(`.cache-kind[data-kind="${kind}"]`);
    const used = cacheUsage?.[kind];
    const cap = admin.settings?.[capKey];
    let count = "Đang đọc…";
    if (used) count = `${used.files.toLocaleString("vi-VN")} ảnh`;
    else if (cacheUsage === null) count = "Chưa đọc được";
    let usedText = "";
    if (used) usedText = `Đang dùng ${megabytes(used.bytes)}${cap ? ` / ${cap.toLocaleString("vi-VN")}` : ""} MB`;
    const countBox = row.querySelector(".cache-count");
    // Rewriting the same count would have a screen reader read it again on every save and every follow-up read.
    if (countBox.textContent !== count) countBox.textContent = count;
    row.querySelector(".cache-used").textContent = usedText;
    row.querySelector(".cache-meter span").style.width = used && cap ? `${Math.min(100, (used.bytes / (cap * BYTES_PER_MB)) * 100)}%` : "0";
  }
}

let usageAsked = 0;
let trimFollowed = 0;

const underCaps = () => cacheUsage && Object.entries(CACHE_CAPS).every(([kind, capKey]) => cacheUsage[kind].bytes <= admin.settings[capKey] * BYTES_PER_MB);

// A lower cap is trimmed in the background, so read again until the usage fits, for a few seconds at most.
async function followTrim() {
  const followed = ++trimFollowed;
  for (let tries = 5; tries > 0; tries--) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    if (followed !== trimFollowed || !$("other").open) return;
    await refreshCacheUsage();
    if (underCaps()) return;
  }
}

async function refreshCacheUsage() {
  const asked = ++usageAsked;
  let usage = null;
  try {
    const r = await fetch("/api/admin/cache", { cache: "no-store" });
    if (r.ok) usage = await r.json();
  } catch {}
  // A clear pressed meanwhile already showed newer numbers.
  if (asked === usageAsked) showCacheUsage(usage);
}

$("cache-clear").onclick = async () => {
  const button = $("cache-clear");
  button.disabled = true;
  setNote(CACHE_BOX, "Đang xóa…");
  usageAsked++;
  trimFollowed++;
  try {
    const r = await fetch("/api/admin/cache/clear", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (!r.ok) throw new Error(String(r.status));
    const left = await r.json();
    // A read that started during the sweep may answer after it with files the sweep then removed.
    usageAsked++;
    showCacheUsage(left);
    setNote(CACHE_BOX, "Đã xóa. Ảnh được làm lại khi có người xem.", "done");
  } catch {
    setNote(CACHE_BOX, "Không xóa được, thử lại sau giây lát.", "error");
    refreshCacheUsage();
  } finally {
    button.disabled = false;
  }
};

$("cache-open").onclick = async () => {
  setNote(CACHE_BOX, "");
  try {
    const r = await fetch("/api/admin/cache/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (!r.ok) throw new Error(String(r.status));
  } catch {
    setNote(CACHE_BOX, "Không mở được thư mục cache.", "error");
  }
};

function openOther() {
  setNote(CACHE_BOX, "");
  showCacheUsage(undefined);
  refreshCacheUsage();
  $("other").showModal();
  refreshSettings((saved) => {
    if (!dirty(OTHER_FORM)) fillOtherForm();
    if (saved === false) showUnsaved(OTHER_FORM);
  });
}

$("other-open").onclick = openOther;
guardClose($("other"), OTHER_FORM, $("other-close"));
onClosed($("other"));

$("other-form").oninput = () => syncForm(OTHER_FORM);
$("other-form").onsubmit = async (e) => {
  e.preventDefault();
  const before = admin.settings;
  const data = await postSettings(
    OTHER_FORM,
    "/api/admin/settings",
    settingsBody({
      http_port: portValue("f-http-port"),
      preview_cache_mb: portValue("f-preview-cache"),
      thumb_cache_mb: portValue("f-thumb-cache"),
    }),
  );
  if (!data) return;
  if (data.settings.http_port !== before.http_port) {
    // Same host name, so the page stays on this computer and keeps being the admin page.
    const next = new URL(location.href);
    next.port = String(data.settings.http_port);
    next.pathname = "/";
    next.search = "";
    next.hash = "other";
    location.assign(next.href);
    return;
  }
  admin.settings = data.settings;
  admin.addresses = data.addresses;
  fillOtherForm();
  showSaved(OTHER_FORM, data.saved, "Đã lưu.");
  if (Object.values(CACHE_CAPS).some((key) => data.settings[key] !== before[key])) followTrim();
};
