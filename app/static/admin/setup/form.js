function fillSettingsForm() {
  const { ftp, http_port, preview_cache_mb } = admin.settings;
  $("f-http-port").value = http_port;
  $("f-preview-cache").value = preview_cache_mb;
  if (ftp) {
    $("f-user").value = ftp.user;
    $("f-password").value = ftp.password;
    $("f-ftp-port").value = ftp.port;
    [$("f-passive-low").value, $("f-passive-high").value] = ftp.passive_ports;
  }
  admin.edited = false;
  showErrors({});
}

const FIELD_INPUTS = {
  "ftp.user": ["f-user"],
  "ftp.password": ["f-password"],
  "ftp.port": ["f-ftp-port"],
  "ftp.passive_ports": ["f-passive-low", "f-passive-high"],
  http_port: ["f-http-port"],
  preview_cache_mb: ["f-preview-cache"],
};

function showErrors(errors) {
  for (const [field, inputs] of Object.entries(FIELD_INPUTS)) {
    const code = errors[field];
    const err = document.querySelector(`.err[data-for="${field}"]`);
    err.textContent = !code ? "" : ERROR_TEXT[code] ?? "Chưa đúng quy tắc bên trên.";
    for (const id of inputs) $(id).setAttribute("aria-invalid", String(!!code));
  }
}

function setNote(text, kind = "") {
  $("settings-note").textContent = text;
  $("settings-note").className = kind;
}

// An empty or non-numeric box is sent as is, so the server's one set of rules decides and names the field.
const portValue = (id) => {
  const text = $(id).value.trim();
  return /^\d+$/.test(text) ? Number(text) : text;
};

$("settings-form").oninput = () => (admin.edited = true);
$("settings-form").onsubmit = async (e) => {
  e.preventDefault();
  const before = admin.settings;
  const body = {
    http_port: portValue("f-http-port"),
    preview_cache_mb: portValue("f-preview-cache"),
    ftp: before.ftp && {
      user: $("f-user").value,
      password: $("f-password").value,
      port: portValue("f-ftp-port"),
      passive_ports: [portValue("f-passive-low"), portValue("f-passive-high")],
    },
  };
  showErrors({});
  setNote("Đang áp dụng…");
  $("settings-save").disabled = true;
  let r;
  try {
    r = await fetch("/api/admin/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch {
    setNote("Mất kết nối tới máy chủ.", "error");
    return;
  } finally {
    $("settings-save").disabled = false;
  }
  if (r.status === 400) {
    const { errors } = await r.json();
    showErrors(errors);
    let text = SAVE_ERROR_TEXT[errors[""]];
    if (!text && (errors.ftp || errors[""])) text = "Trang cần tải lại để khớp với máy chủ.";
    setNote(text ?? "Chưa lưu. Sửa các ô báo lỗi.", "error");
    return;
  }
  if (!r.ok) {
    setNote(r.status === 409 ? "Đang áp dụng một thay đổi khác, thử lại sau giây lát." : `Không lưu được: ${await r.text()}`, "error");
    return;
  }
  const data = await r.json();
  if (data.settings.http_port !== before.http_port) {
    // Same host name, so the page stays on this computer and keeps being the admin page.
    const next = new URL(location.href);
    next.port = String(data.settings.http_port);
    next.pathname = "/";
    next.search = "";
    next.hash = "setup";
    location.assign(next.href);
    return;
  }
  const ftpChanged = JSON.stringify(before.ftp) !== JSON.stringify(data.settings.ftp);
  admin.settings = data.settings;
  admin.addresses = data.addresses;
  renderSetup();
  fillSettingsForm();
  if (data.saved === false) setNote(UNSAVED_TEXT, "error");
  else setNote(ftpChanged ? "Đã áp dụng. Sửa profile FTP trong máy ảnh cho khớp các giá trị mới ở bảng Address, Port, User, Password." : "Đã lưu.", "done");
};
