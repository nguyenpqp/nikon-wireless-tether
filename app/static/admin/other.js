const OTHER_FORM = {
  fields: { http_port: ["f-http-port"], preview_cache_mb: ["f-preview-cache"], thumb_cache_mb: ["f-thumb-cache"] },
  note: $("other-note"),
  save: $("other-save"),
  edited: false,
};

function fillOtherForm() {
  const { http_port, preview_cache_mb, thumb_cache_mb } = admin.settings;
  $("v-admin-url").textContent = `http://localhost:${http_port}`;
  $("f-http-port").value = http_port;
  $("f-preview-cache").value = preview_cache_mb;
  $("f-thumb-cache").value = thumb_cache_mb;
  OTHER_FORM.edited = false;
  showErrors(OTHER_FORM, {});
}

function openOther() {
  setNote(OTHER_FORM, "");
  $("other").showModal();
  refreshSettings((saved) => {
    if (!OTHER_FORM.edited) fillOtherForm();
    if (saved === false) setNote(OTHER_FORM, UNSAVED_TEXT, "error");
  });
}

$("other-open").onclick = openOther;
$("other-close").onclick = () => $("other").close();
closeOnBackdrop($("other"), () => OTHER_FORM.edited);
onClosed($("other"));

$("other-form").oninput = () => (OTHER_FORM.edited = true);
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
  if (data.saved === false) setNote(OTHER_FORM, UNSAVED_TEXT, "error");
  else setNote(OTHER_FORM, "Đã lưu.", "done");
};
