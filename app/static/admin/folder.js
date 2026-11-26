async function chooseReceiveFolder() {
  const button = $("change-folder");
  const label = button.querySelector("span");
  button.disabled = true;
  label.textContent = "Đang chờ chọn thư mục…";
  try {
    const r = await fetch("/api/folder/choose", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (r.status === 409) alert("Hộp thoại chọn thư mục đang mở trên máy tính này.");
    else if (!r.ok) alert(`Không đổi được thư mục: ${await r.text()}`);
    else if ((await r.json()).saved === false) alert("Đã đổi thư mục, nhưng chưa ghi được vào file cài đặt (xem log ở Terminal), nên lần chạy sau sẽ không nhớ thư mục này.");
  } catch {
    alert("Mất kết nối tới máy chủ.");
  } finally {
    button.disabled = false;
    label.textContent = changeFolderLabel(document.body.classList.contains("folder-missing"));
  }
}

$("change-folder").onclick = chooseReceiveFolder;

$("retry-folder").onclick = async () => {
  const button = $("retry-folder");
  button.disabled = true;
  try {
    const r = await fetch("/api/folder/retry", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (r.status === 409) alert(ALBUM_ERROR.missing);
    else if (!r.ok) alert(`Không thử lại được: ${await r.text()}`);
  } catch {
    alert("Mất kết nối tới máy chủ.");
  } finally {
    button.disabled = false;
  }
};

$("folder-label").onclick = async () => {
  try {
    const r = await fetch("/api/folder/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (!r.ok) alert(`Không mở được thư mục: ${await r.text()}`);
  } catch {
    alert("Mất kết nối tới máy chủ.");
  }
};
