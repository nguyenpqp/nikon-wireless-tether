async function renderAlbums(data) {
  if (shareView.qr.size) {
    try {
      await loadQr();
    } catch {}
  }
  $("album-list").replaceChildren(...data.albums.map((album) => albumRow(album, data)));
}

const IN_HOUSE = "Trong nhà (cùng Wi-Fi với máy này)";

function albumLinks(album, data) {
  if (!data.on || !data.listening) return [];
  const path = `/a/${album.secret}/`;
  const links = [];
  if (data.remote?.state === "on") links.push(["Ở xa (qua Internet)", data.remote.url + path]);
  for (const ip of data.addresses) links.push([IN_HOUSE, `http://${ip}:${data.port}${path}`]);
  return links;
}

function albumRow(album, data) {
  const row = document.createElement("div");
  row.className = album.missing ? "album missing" : "album";
  const name = document.createElement("input");
  name.className = "album-name";
  name.value = album.name;
  name.maxLength = 80;
  name.setAttribute("aria-label", "Tên album");
  name.onchange = () => shareAction("albums/rename", { id: album.id, name: name.value });
  const path = document.createElement("div");
  path.className = "album-path";
  path.textContent = album.missing || album.count === null ? `${album.path} · không thấy thư mục` : `${album.path} · ${album.count} ảnh`;
  if (album.shooting) {
    const badge = document.createElement("div");
    badge.className = "album-badge";
    badge.textContent = "Thư mục nhận ảnh";
    row.append(badge);
  }
  row.append(name, path);
  if (album.shooting) row.append(hint("Máy ảnh gửi ảnh vào thư mục này."));
  if (album.missing) row.append(hint("Không thấy thư mục (đã xóa, đổi tên hoặc ổ đĩa đã rút), nên album ngừng chia sẻ: người mở link thấy album đang tạm tắt."));
  else if (!album.on) row.append(hint("Đang tắt: người mở link thấy album đang tạm tắt. Bật lại thì link cũ dùng tiếp, và trang đang mở tự hiện lại ảnh."));
  else for (const [label, url] of albumLinks(album, data)) row.append(albumLink(label, url));
  if (album.on && !data.on) row.append(hint("Chưa có link vì chia sẻ đang tắt, xem phần Bật chia sẻ."));
  else if (album.on && !data.listening) row.append(hint("Link chưa mở được, xem phần Bật chia sẻ."));
  const actions = document.createElement("div");
  actions.className = "album-row";
  if (album.missing) {
    actions.append(pill("Thử lại", (b) => shareAction("albums/retry", { id: album.id }, b)));
    if (!album.shooting) actions.append(pill("Chọn thư mục khác", (b) => shareAction("albums/relocate", { id: album.id }, b)));
    else if (!$("change-folder").hidden) actions.append(pill("Chọn thư mục khác", chooseReceiveFolder));
  }
  const toggle = pill(album.on ? "Tắt album" : "Bật album", (b) => shareAction(album.on ? "albums/off" : "albums/on", { id: album.id }, b));
  toggle.setAttribute("aria-label", `${toggle.textContent} "${album.name}"`);
  actions.append(
    toggle,
    pill("Đổi link", (b) => confirm(`Đổi link của album "${album.name}"? Link cũ sẽ không dùng được nữa, kể cả với người đang xem.`) && shareAction("albums/link", { id: album.id }, b)),
  );
  if (!album.shooting) {
    actions.append(pill("Xóa album", (b) => confirm(`Xóa album "${album.name}"? Link của nó ngừng chạy hẳn, không bật lại được. Muốn tạm ngưng thì dùng Tắt album. Ảnh trong thư mục vẫn giữ nguyên.`) && shareAction("albums/remove", { id: album.id }, b), "danger"));
  }
  row.append(actions);
  return row;
}

function pill(text, onclick, extra) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = extra ? `pill ${extra}` : "pill";
  b.textContent = text;
  b.onclick = () => onclick(b);
  return b;
}

function copyPill(url) {
  return pill("Chép link", async (b) => {
    try {
      await navigator.clipboard.writeText(url);
      b.textContent = "Đã chép";
    } catch {
      b.textContent = "Không chép được, hãy chọn link và chép tay";
    }
    setTimeout(() => (b.textContent = "Chép link"), 2000);
  });
}

function albumLink(label, url) {
  const box = document.createElement("div");
  box.className = "album-link";
  const caption = document.createElement("span");
  caption.textContent = label;
  const link = document.createElement("a");
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener";
  link.textContent = url;
  const buttons = document.createElement("div");
  buttons.className = "album-row";
  const shown = shareView.qr.has(url);
  const qr = pill(shown ? "Ẩn mã QR" : "Mã QR", async () => {
    if (shareView.qr.has(url)) shareView.qr.delete(url);
    else shareView.qr.add(url);
    renderAlbums(shareView.data);
  });
  buttons.append(copyPill(url), qr);
  box.append(caption, link, buttons);
  if (shown) box.append(qrTile(url, `qr-album-${++shareView.ids}`));
  return box;
}
