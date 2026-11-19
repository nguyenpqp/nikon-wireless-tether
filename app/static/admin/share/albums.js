async function renderAlbums(data) {
  if (shareView.qr.size) {
    try {
      await loadQr();
    } catch {}
  }
  const albums = data.albums.length ? data.albums.map((album) => albumRow(album, data)) : [hint("Chưa có album nào. Bấm Thêm album… và chọn một thư mục ảnh.")];
  $("album-list").replaceChildren(folderRow(data), ...albums);
}

const IN_HOUSE = "Trong nhà (cùng Wi-Fi với máy này)";

function folderRow(data) {
  const { folder } = data;
  const row = document.createElement("div");
  row.className = "album";
  const name = document.createElement("div");
  name.className = "album-name";
  name.textContent = "Thư mục đang chụp";
  const path = document.createElement("div");
  path.className = "album-path";
  path.textContent = `${folder.path} · ${folder.count} ảnh`;
  row.append(name, path);
  if (!folder.on) row.append(hint("Đang tắt: điện thoại, iPad trong nhà không mở được thư mục này."));
  else if (data.addresses.length === 0) row.append(hint(NO_LAN_HINT));
  else for (const ip of data.addresses) row.append(albumLink(IN_HOUSE, `http://${ip}:${data.viewer_port}`));
  const actions = document.createElement("div");
  actions.className = "album-row";
  const toggle = pill(folder.on ? "Tắt chia sẻ" : "Bật chia sẻ", (b) => shareAction(folder.on ? "folder/off" : "folder/on", {}, b));
  toggle.setAttribute("aria-label", `${toggle.textContent} thư mục đang chụp`);
  actions.append(toggle);
  row.append(actions);
  return row;
}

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
  row.className = "album";
  const name = document.createElement("input");
  name.className = "album-name";
  name.value = album.name;
  name.maxLength = 80;
  name.setAttribute("aria-label", "Tên album");
  name.onchange = () => shareAction("albums/rename", { id: album.id, name: name.value });
  const path = document.createElement("div");
  path.className = "album-path";
  path.textContent = album.count === null ? `${album.path} · không thấy thư mục (ổ đĩa đã rút?)` : `${album.path} · ${album.count} ảnh`;
  row.append(name, path);
  for (const [label, url] of albumLinks(album, data)) row.append(albumLink(label, url));
  if (data.on && !data.listening) row.append(hint("Link chưa mở được, xem phần Bật chia sẻ."));
  const actions = document.createElement("div");
  actions.className = "album-row";
  actions.append(
    pill("Đổi link", (b) => confirm(`Đổi link của album "${album.name}"? Link cũ sẽ không dùng được nữa, kể cả với người đang xem.`) && shareAction("albums/link", { id: album.id }, b)),
    pill("Bỏ chia sẻ", (b) => confirm(`Bỏ album "${album.name}"? Link của nó sẽ không dùng được nữa. Ảnh trong thư mục vẫn giữ nguyên.`) && shareAction("albums/remove", { id: album.id }, b), "danger"),
  );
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
