const OTHER_FORM = newForm({
  fields: { http_port: ["f-http-port"], preview_cache_mb: ["f-preview-cache"], thumb_cache_mb: ["f-thumb-cache"] },
  note: $("other-note"),
  save: $("other-save"),
});

function fillOtherForm() {
  const { http_port, preview_cache_mb, thumb_cache_mb } = admin.settings;
  $("v-admin-url").textContent = `http://localhost:${http_port}`;
  fillForm(OTHER_FORM, { "f-http-port": http_port, "f-preview-cache": preview_cache_mb, "f-thumb-cache": thumb_cache_mb });
}

const CACHE_BOX = { note: $("cache-note") };
const megabytes = (bytes) => (bytes / (1 << 20)).toLocaleString("vi-VN", { maximumFractionDigits: 1 });

function showCacheUsage(usage) {
  $("cache-usage").textContent = usage
    ? `Đang dùng ${megabytes(usage.thumbs)} MB ảnh thu nhỏ, ${megabytes(usage.previews)} MB ảnh xem trước.`
    : "Chưa đọc được dung lượng đang dùng.";
}

let usageAsked = 0;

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
  try {
    const r = await fetch("/api/admin/cache/clear", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (!r.ok) throw new Error(String(r.status));
    showCacheUsage(await r.json());
    setNote(CACHE_BOX, "Đã xóa. Ảnh được làm lại khi có người xem.", "done");
  } catch {
    setNote(CACHE_BOX, "Không xóa được, thử lại sau giây lát.", "error");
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
  $("cache-usage").textContent = "Đang đọc dung lượng đang dùng…";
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
};
