const ERROR_TEXT = {
  conflict: "Trùng với một cổng khác của chương trình. Cổng FTP, dải PASV, cổng trang quản trị và Cổng album phải khác nhau.",
  held: "Chương trình đang dùng cổng này cho phần còn lại. Đổi cổng kia trước, lưu, rồi đổi cổng này.",
  in_use: "Cổng này đang có chương trình khác dùng. Chọn cổng khác.",
  unavailable: "Không mở được cổng này (bị chặn hoặc cần quyền quản trị).",
  reserved: "Tên anonymous là đăng nhập ẩn danh, máy chủ FTP không hỏi mật khẩu. Chọn tên khác.",
};
const SAVE_ERROR_TEXT = {
  folder_missing: "Chưa lưu: thư mục ảnh không còn nữa (bị xóa hoặc đổi tên). Bấm Đổi thư mục ở đầu cửa sổ này, rồi lưu lại.",
  ftp_down: "Máy chủ FTP đã dừng và không mở lại được, nên máy ảnh chưa gửi ảnh được. Sửa ô báo lỗi nếu có rồi bấm Lưu để thử lại, hoặc khởi động lại tether.",
};
const UNSAVED_TEXT = "Đã áp dụng nhưng chưa ghi được vào file cài đặt (xem log ở Terminal), nên lần chạy sau sẽ dùng giá trị cũ. Bấm Lưu và áp dụng để ghi lại.";

function startAdmin() {
  admin.on = true;
  $("admin").hidden = $("delete").hidden = false;
  // An admin port change moves the page to the new port with this hash.
  if (location.hash === "#other") {
    history.replaceState(history.state, "", location.pathname);
    openOther();
  } else if (state.total === 0) openSetup(true);
}

const SETUP_MODES = ["router", "ap", "hotspot"];

function showVariant(key, value) {
  for (const el of $("setup-ftp").querySelectorAll(`[data-${key}]`)) el.hidden = el.dataset[key] !== value;
}

function setSetupMode(mode) {
  showVariant("mode", mode);
  for (const m of SETUP_MODES) $(`mode-${m}`).setAttribute("aria-pressed", String(m === mode));
}

for (const m of SETUP_MODES) {
  $(`mode-${m}`).onclick = () => {
    store("setup-mode", m);
    setSetupMode(m);
  };
}
const savedMode = stored("setup-mode");
setSetupMode(SETUP_MODES.includes(savedMode) ? savedMode : "router");

function setHotspotOs(os) {
  showVariant("os", os);
  for (const b of $("setup-ftp").querySelectorAll("[data-pick]")) b.hidden = b.dataset.pick === os;
}

for (const b of $("setup-ftp").querySelectorAll("[data-pick]")) b.onclick = () => setHotspotOs(b.dataset.pick);
// Only the machine running tether sees this card, so its browser names the OS that would host the Wi-Fi.
setHotspotOs(/Macintosh|Mac OS X/.test(navigator.userAgent) ? "mac" : "windows");

function openSetup(auto) {
  admin.autoOpened = auto;
  $("setup").showModal();
  refreshSettings(fillSetup);
}

const closeSetup = () => $("setup").close();

const within = (el, e) => {
  const r = el.getBoundingClientRect();
  return e.clientX >= r.left && e.clientX < r.right && e.clientY >= r.top && e.clientY < r.bottom;
};

function closeOnBackdrop(dialog, close) {
  let pressStartedOnBackdrop = false;
  const onBackdrop = (e) => e.target === dialog && !within(dialog, e);
  dialog.addEventListener("pointerdown", (e) => (pressStartedOnBackdrop = onBackdrop(e)));
  dialog.addEventListener("click", (e) => pressStartedOnBackdrop && onBackdrop(e) && close());
}

let discarding = null;

// The delete popup rewrites all of its own parts each time it opens, so only the parts this ask changes are set here.
function askDiscard(discard) {
  discarding = discard;
  $("confirm-title").textContent = "Bỏ thay đổi chưa lưu?";
  $("confirm-text").textContent = "Các ô đã sửa trở về giá trị đã lưu.";
  $("confirm-warn").hidden = true;
  const ok = $("confirm-ok");
  ok.hidden = ok.disabled = false;
  ok.textContent = "Bỏ thay đổi";
  ok.classList.remove("permanent");
  $("confirm-cancel").textContent = "Tiếp tục sửa";
  $("confirm-cancel").disabled = false;
  $("confirm").showModal();
}

// In the capture phase so that the delete popup's own OK handler, which expects a photo delete to be pending, never runs.
$("confirm").addEventListener(
  "click",
  (e) => {
    if (!discarding || e.target !== $("confirm-ok")) return;
    e.stopPropagation();
    const discard = discarding;
    $("confirm").close();
    discard();
  },
  true,
);
$("confirm").addEventListener("close", () => (discarding = null));

// Whichever way the dialog closes, its boxes go back to the saved values; with edits, ×, Esc and the backdrop ask first.
function guardClose(dialog, form, closeButton) {
  const close = () => (dirty(form) ? askDiscard(() => dialog.close()) : dialog.close());
  closeButton.onclick = close;
  closeOnBackdrop(dialog, close);
  dialog.addEventListener("cancel", (e) => {
    if (!dirty(form)) return;
    e.preventDefault();
    close();
  });
  dialog.addEventListener("close", () => discardEdits(form));
}

function onClosed(dialog, cleanup) {
  dialog.addEventListener("close", () => {
    cleanup?.();
    const a = document.activeElement;
    // Opened with nothing focused, the dialog keeps the focus after closing until it falls to the body.
    if (a === document.body || dialog.contains(a)) $("admin-open").focus({ preventScroll: true });
  });
}

$("setup-open").onclick = () => openSetup(false);
onClosed($("setup"), () => {
  admin.autoOpened = false;
});
