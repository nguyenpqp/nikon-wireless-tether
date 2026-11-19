function loadQr() {
  admin.qr ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "/qrcode.js";
    script.onload = resolve;
    script.onerror = reject;
    document.head.append(script);
  });
  return admin.qr;
}

async function refreshSettings(withForm) {
  const data = await fetchSettings();
  if (!data) return;
  admin.settings = data.settings;
  admin.addresses = data.addresses;
  renderSetup();
  if (withForm && !admin.edited) fillSettingsForm();
  if (data.saved === false) {
    $("edit").open = true;
    setNote(UNSAVED_TEXT, "error");
  }
  clearInterval(admin.poll);
  admin.poll = setInterval(pollAddresses, 4000);
}

async function fetchSettings() {
  try {
    const r = await fetch("/api/admin/settings", { cache: "no-store" });
    return r.ok ? await r.json() : null;
  } catch {
    return null;
  }
}

const addressesShown = () => $("setup").open || $("share").open;

async function pollAddresses() {
  if (!addressesShown()) {
    clearInterval(admin.poll);
    admin.poll = 0;
    return;
  }
  const addresses = (await fetchSettings())?.addresses;
  if (!addresses || JSON.stringify(addresses) === JSON.stringify(admin.addresses)) return;
  admin.addresses = addresses;
  renderAddresses();
  if ($("share").open && !shareView.acting) refreshShare();
}

const NO_LAN_HINT = "Chưa thấy mạng LAN nào. Nối máy tính vào Wi-Fi, địa chỉ sẽ hiện ở đây sau vài giây.";

function renderSetup() {
  const { ftp } = admin.settings;
  $("setup-ftp").hidden = !ftp;
  $("setup-noftp").hidden = !!ftp;
  for (const el of document.querySelectorAll(".ftp-only")) el.hidden = !ftp;
  if (ftp) {
    renderAddresses();
    $("v-port").textContent = ftp.port;
    $("v-user").textContent = ftp.user;
    $("v-password").textContent = ftp.password;
    renderCameraStatus();
  }
}

function renderAddresses() {
  const address = $("v-address");
  address.replaceChildren();
  if (admin.addresses.length === 0) address.append("<IP của máy tính này>", hint(NO_LAN_HINT));
  else {
    address.append(admin.addresses.join(", "));
    if (admin.addresses.length > 1) address.append(hint("Chọn một IP cùng mạng với máy ảnh."));
  }
}

function hint(text) {
  const small = document.createElement("small");
  small.textContent = text;
  return small;
}

function qrTile(url, altId) {
  const tile = document.createElement("div");
  tile.className = "qr";
  if (window.qrcode) {
    const code = qrcode(0, "M");
    code.addData(url);
    code.make();
    tile.innerHTML = code.createSvgTag({ cellSize: 4, margin: 16, scalable: true, alt: { text: url, id: altId } });
  }
  return tile;
}
