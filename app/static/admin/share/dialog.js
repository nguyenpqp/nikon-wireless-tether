const shareView = { data: null, qr: new Set(), ids: 0, acting: 0 };
const ALBUM_ERROR = {
  duplicate: "Thư mục này đã là một album.",
  not_a_folder: "Không mở được thư mục đó.",
  invalid_name: "Tên album cần từ 1 đến 80 ký tự.",
  no_album: "Album này không còn nữa.",
  unsaved: "Chưa ghi được vào file cài đặt (xem log ở Terminal), nên chưa đổi gì.",
  unsaved_for_run: "Đã đổi cho lần chạy này, nhưng chưa ghi được vào file cài đặt (xem log ở Terminal), nên lần chạy sau sẽ dùng lựa chọn cũ.",
};
const INSTALL_TAILSCALE = {
  darwin: ["Cài Tailscale cho macOS từ ", ["tailscale.com/download", "https://tailscale.com/download/mac"], ", mở ứng dụng và đăng nhập."],
  win32: ["Cài Tailscale cho Windows từ ", ["tailscale.com/download", "https://tailscale.com/download/windows"], " (hoặc chạy winget install tailscale.tailscale), mở ứng dụng và đăng nhập."],
};
const REMOTE_TEXT = {
  on: (r) => ["Link ở xa đang hoạt động qua Tailscale Funnel tại ", [r.url, r.url], "."],
  off: () => ["Tailscale đã sẵn sàng nhưng Funnel chưa trỏ vào chương trình này. Bấm Kiểm tra lại để bật."],
  stale: () => ["Funnel còn trỏ vào cổng chia sẻ cũ của chương trình. Bấm Kiểm tra lại để chuyển sang cổng mới."],
  missing: (r, platform) => ["Link ở xa cần Tailscale, máy này chưa có. ", ...(INSTALL_TAILSCALE[platform] ?? ["Cài Tailscale từ ", ["tailscale.com/download", "https://tailscale.com/download"], " và đăng nhập."]), " Rồi bấm Kiểm tra lại."],
  stopped: () => ["Tailscale đang tắt. Mở ứng dụng Tailscale, bật kết nối, rồi bấm Kiểm tra lại."],
  needs_login: () => ["Tailscale chưa đăng nhập. Mở ứng dụng Tailscale, đăng nhập, rồi bấm Kiểm tra lại."],
  no_https: () => ["Tailnet chưa bật HTTPS. Vào ", ["trang DNS của Tailscale", "https://login.tailscale.com/admin/dns"], ", bật HTTPS Certificates, rồi bấm Kiểm tra lại."],
  no_funnel: () => ["Tailnet chưa cho máy này dùng Funnel. Làm theo ", ["hướng dẫn bật Funnel", "https://tailscale.com/kb/1223/funnel"], " (thêm quyền funnel trong Access controls), rồi bấm Kiểm tra lại."],
  port_blocked: () => ["Tailnet không cho Funnel dùng cổng 443. Sửa funnel-ports trong Access controls của Tailscale, rồi bấm Kiểm tra lại."],
  busy: (r) => ["Tailscale trên máy này đang chia sẻ thứ khác ở ", [r.url, r.url], ", nên chương trình không ghi đè. Tắt nó (lệnh tailscale funnel status để xem), rồi bấm Kiểm tra lại."],
  failed: (r) => [`Tailscale báo lỗi: ${r.detail}. Sửa rồi bấm Kiểm tra lại.`],
};

function richText(parts) {
  const p = document.createElement("p");
  for (const part of parts) {
    if (typeof part === "string") p.append(part);
    else {
      const a = document.createElement("a");
      a.textContent = part[0];
      a.href = part[1];
      a.target = "_blank";
      a.rel = "noopener";
      p.append(a);
    }
  }
  return p;
}

function openShare() {
  closeSetup();
  $("share").showModal();
  $("share-open").setAttribute("aria-expanded", "true");
  refreshSettings(false);
  refreshShare();
}

$("share-open").onclick = openShare;
$("share-close").onclick = () => $("share").close();
$("setup-share").onclick = openShare;
closeOnBackdrop($("share"));
const visibleShareOpener = () => $($("share-open").getClientRects().length ? "share-open" : "setup-open");
onClosed($("share"), $("share-open"), null, visibleShareOpener);

async function refreshShare() {
  try {
    renderShare(await getJson("/api/admin/share"));
  } catch {}
}

async function shareAction(action, body, button) {
  $("album-note").textContent = "";
  if (button) button.disabled = true;
  shareView.acting++;
  try {
    const r = await fetch(`/api/admin/share/${action}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = r.headers.get("Content-Type") === "application/json" ? await r.json() : null;
    if (r.ok) renderShare(data);
    else if (r.status === 409 && !data) $("album-note").textContent = "Hộp thoại chọn thư mục đang mở trên máy tính này.";
    else {
      $("album-note").textContent = ALBUM_ERROR[data?.error] ?? `Không làm được (lỗi ${r.status}).`;
      if (data?.error === "unsaved_for_run") refreshShare();
    }
  } catch {
    $("album-note").textContent = "Mất kết nối tới máy chủ.";
  } finally {
    shareView.acting--;
    if (button) button.disabled = false;
  }
}

$("album-add").onclick = (e) => shareAction("albums/add", {}, e.currentTarget);
$("share-toggle").onclick = (e) => shareAction(shareView.data?.on ? "off" : "on", {}, e.currentTarget);
$("share-check").onclick = (e) => shareAction("on", {}, e.currentTarget);

function renderShare(data) {
  shareView.data = data;
  const { on, remote } = data;
  const toggle = $("share-toggle");
  toggle.textContent = on ? "Tắt chia sẻ" : "Bật chia sẻ";
  toggle.classList.toggle("on", on);
  $("share-text").textContent =
    data.error === "port_in_use"
      ? `Cổng ${data.port} đang có chương trình khác dùng, nên chưa bật được. Chạy lại tether với --share-port và một cổng khác.`
      : on
        ? "Đang chia sẻ. Gửi link của từng album cho người nhà: link trong nhà khi họ cùng Wi-Fi với máy này, link ở xa khi họ ở nơi khác."
        : "Đang tắt: chưa ai mở được link album.";
  const box = $("share-remote");
  box.dataset.state = remote?.state ?? "";
  box.replaceChildren(...(on && remote ? [richText(REMOTE_TEXT[remote.state](remote, data.platform))] : []));
  $("share-check").hidden = !on || remote?.state === "on";
  // Typing a new name must not be undone by a refresh that another change set off.
  if (!document.activeElement.matches("#album-list input")) renderAlbums(data);
}
