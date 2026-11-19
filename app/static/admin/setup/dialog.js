const ERROR_TEXT = {
  conflict: "Trùng với một cổng khác trong cài đặt.",
  held: "Chương trình đang dùng cổng này cho phần còn lại. Đổi cổng kia trước, lưu, rồi đổi cổng này.",
  in_use: "Cổng này đang có chương trình khác dùng. Chọn cổng khác.",
  unavailable: "Không mở được cổng này (bị chặn hoặc cần quyền quản trị).",
  reserved: "Tên anonymous là đăng nhập ẩn danh, máy chủ FTP không hỏi mật khẩu. Chọn tên khác.",
};
const SAVE_ERROR_TEXT = {
  folder_missing: "Chưa lưu: thư mục ảnh không còn nữa (bị xóa hoặc đổi tên). Bấm nút Đổi thư mục (hình bút chì cạnh tên thư mục), rồi lưu lại.",
  ftp_down: "Máy chủ FTP đã dừng và không mở lại được, nên máy ảnh chưa gửi ảnh được. Sửa ô báo lỗi nếu có rồi bấm Lưu để thử lại, hoặc khởi động lại tether.",
};
const UNSAVED_TEXT = "Đã áp dụng nhưng chưa ghi được vào file cài đặt (xem log ở Terminal), nên lần chạy sau sẽ dùng giá trị cũ. Bấm Lưu và áp dụng để ghi lại.";

function startAdmin() {
  admin.on = true;
  $("setup-open").hidden = $("share-open").hidden = false;
  $("select-open").hidden = $("delete").hidden = false;
  if (location.hash === "#setup") {
    history.replaceState(history.state, "", location.pathname);
    openSetup(false);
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
  $("setup-open").setAttribute("aria-expanded", "true");
  refreshSettings(true);
}

const closeSetup = () => $("setup").close();

const within = (el, e) => {
  const r = el.getBoundingClientRect();
  return e.clientX >= r.left && e.clientX < r.right && e.clientY >= r.top && e.clientY < r.bottom;
};

function closeOnBackdrop(dialog, keep = () => false) {
  let pressStartedOnBackdrop = false;
  const onBackdrop = (e) => e.target === dialog && !within(dialog, e);
  dialog.addEventListener("pointerdown", (e) => (pressStartedOnBackdrop = onBackdrop(e)));
  dialog.addEventListener("click", (e) => pressStartedOnBackdrop && onBackdrop(e) && !keep(e) && dialog.close());
}

function onClosed(dialog, button, cleanup, opener = () => button) {
  dialog.addEventListener("close", () => {
    button.setAttribute("aria-expanded", "false");
    cleanup?.();
    const a = document.activeElement;
    // Opened with nothing focused, the dialog keeps the focus after closing until it falls to the body.
    if (a === document.body || dialog.contains(a)) opener().focus({ preventScroll: true });
  });
}

$("setup-open").onclick = () => openSetup(false);
$("setup-close").onclick = closeSetup;
const unsavedAndNotOnSetupButton = (e) => admin.edited && !within($("setup-open"), e);
closeOnBackdrop($("setup"), unsavedAndNotOnSetupButton);
onClosed($("setup"), $("setup-open"), () => {
  admin.autoOpened = false;
});
