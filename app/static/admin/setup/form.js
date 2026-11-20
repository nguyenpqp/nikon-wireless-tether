const SETUP_FORM = {
  fields: {
    "ftp.user": ["f-user"],
    "ftp.password": ["f-password"],
    "ftp.port": ["f-ftp-port"],
    "ftp.passive_ports": ["f-passive-low", "f-passive-high"],
  },
  note: $("settings-note"),
  save: $("settings-save"),
};

function fillSettingsForm() {
  const { ftp } = admin.settings;
  if (ftp) {
    $("f-user").value = ftp.user;
    $("f-password").value = ftp.password;
    $("f-ftp-port").value = ftp.port;
    [$("f-passive-low").value, $("f-passive-high").value] = ftp.passive_ports;
  }
  admin.edited = false;
  showErrors(SETUP_FORM, {});
}

function fillSetup(saved) {
  if (!admin.edited) fillSettingsForm();
  if (saved === false) {
    $("edit").open = true;
    setNote(SETUP_FORM, UNSAVED_TEXT, "error");
  }
}

function showErrors(form, errors) {
  for (const [field, inputs] of Object.entries(form.fields)) {
    const code = errors[field];
    const err = document.querySelector(`.err[data-for="${field}"]`);
    err.textContent = !code ? "" : ERROR_TEXT[code] ?? "Chưa đúng quy tắc bên trên.";
    for (const id of inputs) $(id).setAttribute("aria-invalid", String(!!code));
  }
}

function setNote(form, text, kind = "") {
  form.note.textContent = text;
  form.note.classList.toggle("error", kind === "error");
  form.note.classList.toggle("done", kind === "done");
}

// An empty or non-numeric box is sent as is, so the server's one set of rules decides and names the field.
const portValue = (id) => {
  const text = $(id).value.trim();
  return /^\d+$/.test(text) ? Number(text) : text;
};

// Each dialog sends the settings it does not show as the server last reported them.
const settingsBody = (change) => ({ ...admin.settings, ...change });

// Resolves to the reply's data, or to null once the form says why nothing changed.
async function postSettings(form, url, body) {
  showErrors(form, {});
  setNote(form, "Đang áp dụng…");
  form.save.disabled = true;
  let r;
  try {
    r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch {
    setNote(form, "Mất kết nối tới máy chủ.", "error");
    return null;
  } finally {
    form.save.disabled = false;
  }
  if (r.status === 400) {
    const { errors } = await r.json();
    showErrors(form, errors);
    let text = SAVE_ERROR_TEXT[errors[""]];
    if (!text && !Object.keys(errors).some((field) => field in form.fields)) text = "Trang cần tải lại để khớp với máy chủ.";
    setNote(form, text ?? "Chưa lưu. Sửa các ô báo lỗi.", "error");
    return null;
  }
  if (!r.ok) {
    const body = await r.text();
    let error = null;
    try {
      error = JSON.parse(body).error ?? null;
    } catch {}
    const text = r.status === 409 ? "Đang áp dụng một thay đổi khác, thử lại sau giây lát." : ALBUM_ERROR[error] ?? `Không lưu được: ${error ?? body}`;
    setNote(form, text, "error");
    return null;
  }
  return r.json();
}

$("settings-form").oninput = () => (admin.edited = true);
$("settings-form").onsubmit = async (e) => {
  e.preventDefault();
  const before = admin.settings;
  const data = await postSettings(
    SETUP_FORM,
    "/api/admin/settings",
    settingsBody({
      ftp: before.ftp && {
        user: $("f-user").value,
        password: $("f-password").value,
        port: portValue("f-ftp-port"),
        passive_ports: [portValue("f-passive-low"), portValue("f-passive-high")],
      },
    }),
  );
  if (!data) return;
  const ftpChanged = JSON.stringify(before.ftp) !== JSON.stringify(data.settings.ftp);
  admin.settings = data.settings;
  admin.addresses = data.addresses;
  renderSetup();
  fillSettingsForm();
  if (data.saved === false) setNote(SETUP_FORM, UNSAVED_TEXT, "error");
  else setNote(SETUP_FORM, ftpChanged ? "Đã áp dụng. Sửa profile FTP trong máy ảnh cho khớp các giá trị mới ở bảng Address, Port, User, Password." : "Đã lưu.", "done");
};
