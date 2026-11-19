function clock(seconds) {
  const d = new Date(seconds * 1000);
  const time = d.toLocaleTimeString("vi-VN");
  return d.toDateString() === new Date().toDateString() ? time : `${ymd(d)} · ${time}`;
}


let cameraStatus = null;

const CAMERA_TEXT = {
  none: () => "Chưa thấy máy ảnh kết nối.",
  ftp_off: () => "Chương trình đang chạy với --no-ftp, nên không nhận ảnh qua FTP.",
  ftp_down: () => "Máy chủ FTP đang dừng, máy ảnh không kết nối được. Bấm Lưu và áp dụng trong Sửa cài đặt để thử lại.",
  connected: (c) => `Máy ảnh đang kết nối từ ${c.ip}, đăng nhập lúc ${clock(c.at)}.`,
  idle: (c) => `Máy ảnh đã ngắt kết nối. Lần đăng nhập cuối từ ${c.ip} lúc ${clock(c.at)}.`,
  login_failed: (c) =>
    `Máy ảnh ở ${c.ip} đăng nhập sai ${c.wrong === "user" ? "User" : "Password"} lúc ${clock(c.at)}. Kiểm tra lại ô đó trong profile FTP.`,
};

function renderCameraStatus() {
  if (!admin.settings?.ftp) return;
  const camera = cameraStatus ?? { state: "none" };
  $("camera-status").dataset.state = camera.state;
  $("camera-text").textContent = CAMERA_TEXT[camera.state](camera);
  const newest = state.photos[state.total - 1];
  $("camera-photo").hidden = !newest;
  if (newest) $("camera-photo").textContent = `Ảnh mới nhất: ${newest.name}, ${clock(newest.received_at)}`;
}

const hhmm = (seconds) => new Date(seconds * 1000).toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });

// Each state's label, and a shorter one for phones where it differs.
const CAMERA_LABEL = {
  ftp_off: () => ["FTP tắt"],
  ftp_down: () => ["FTP tắt"],
  none: () => ["Chưa kết nối"],
  connected: () => ["Máy ảnh đang gửi", "Đang gửi"],
  idle: (c) => (c.last_sent ? [`Gửi lần cuối ${hhmm(c.last_sent)}`, `Gửi ${hhmm(c.last_sent)}`] : ["Chưa gửi ảnh"]),
  login_failed: (c) => [c.wrong === "user" ? "Sai user" : "Sai mật khẩu"],
};

function renderCamera() {
  const [long, short = long] = CAMERA_LABEL[cameraStatus.state](cameraStatus);
  const el = $("camera");
  el.hidden = false;
  el.dataset.state = cameraStatus.state;
  el.querySelector(".long").textContent = long;
  el.querySelector(".short").textContent = short;
  el.title = `Máy ảnh: ${long}`;
  // Nothing waits for the camera with --no-ftp; another FTP server fills the folder.
  if (cameraStatus.state === "ftp_off") $("empty").textContent = "Thư mục chưa có ảnh. Ảnh JPEG mới trong thư mục sẽ tự hiện ở đây.";
}
