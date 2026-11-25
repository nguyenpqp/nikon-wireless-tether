// saved holds each box's value as last saved, so typing the saved value back makes the form clean again.
const newForm = (form) => ({ saved: {}, retry: false, busy: false, ...form });

const SETUP_FORM = newForm({
  fields: {
    "ftp.user": ["f-user"],
    "ftp.password": ["f-password"],
    "ftp.port": ["f-ftp-port"],
    "ftp.passive_ports": ["f-passive-low", "f-passive-high"],
  },
  note: $("settings-note"),
  save: $("settings-save"),
});

// Reads the viewer's auto-close check, which only needs to know whether the form holds edits.
Object.defineProperty(admin, "edited", { get: () => dirty(SETUP_FORM) });

const DIRTY_TEXT = "Có thay đổi chưa lưu";

const dirty = (form) => Object.entries(form.saved).some(([id, value]) => $(id).value !== value);

// A disk write still pending (form.retry) keeps Save available on a clean form, since saving again is what retries it.
function syncSave(form) {
  form.save.disabled = form.busy || !(form.retry || dirty(form));
}

// After an edit the note states the form's state and replaces whatever the last save said.
function syncForm(form) {
  if (dirty(form)) setNote(form, DIRTY_TEXT);
  else {
    showErrors(form, {});
    if (form.retry) setNote(form, UNSAVED_TEXT, "error");
    else setNote(form, "");
  }
  syncSave(form);
}

function fillForm(form, values) {
  form.saved = {};
  for (const [id, value] of Object.entries(values)) {
    $(id).value = value;
    form.saved[id] = $(id).value;
  }
  showErrors(form, {});
  syncSave(form);
}

function showUnsaved(form) {
  form.retry = true;
  syncForm(form);
}

function showSaved(form, saved, text) {
  if (saved === false) return showUnsaved(form);
  form.retry = false;
  setNote(form, text, "done");
  syncSave(form);
}

function discardEdits(form) {
  for (const [id, value] of Object.entries(form.saved)) $(id).value = value;
  form.retry = false;
  syncForm(form);
}

function fillSettingsForm() {
  const { ftp } = admin.settings;
  if (ftp) {
    fillForm(SETUP_FORM, { "f-user": ftp.user, "f-password": ftp.password, "f-ftp-port": ftp.port, "f-passive-low": ftp.passive_ports[0], "f-passive-high": ftp.passive_ports[1] });
  }
}

function fillSetup(saved) {
  if (!dirty(SETUP_FORM)) fillSettingsForm();
  if (saved === false) {
    $("edit").open = true;
    showUnsaved(SETUP_FORM);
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
  // Rewriting the same text would have a screen reader read it again on every keystroke.
  if (form.note.textContent !== text) form.note.textContent = text;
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
  form.busy = true;
  syncSave(form);
  let r;
  try {
    r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch {
    setNote(form, "Mất kết nối tới máy chủ.", "error");
    return null;
  } finally {
    form.busy = false;
    syncSave(form);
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

$("settings-form").oninput = () => syncForm(SETUP_FORM);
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
  showSaved(SETUP_FORM, data.saved, ftpChanged ? "Đã áp dụng. Sửa profile FTP trong máy ảnh cho khớp các giá trị mới ở bảng Address, Port, User, Password." : "Đã lưu.");
};
guardClose($("setup"), SETUP_FORM, $("setup-close"));
