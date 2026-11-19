function setSelecting(on) {
  sel.on = on;
  sel.picked.clear();
  sel.last = null;
  document.body.classList.toggle("selecting", on);
  $("selbar").hidden = !on;
  $("select-open").setAttribute("aria-pressed", String(on));
  renderSel();
}

// A deleted tile that had the focus leaves it on the page body, where the next Tab starts over from the top.
function keepFocus() {
  if (!admin.on || (document.activeElement && document.activeElement !== document.body)) return;
  $(viewName() === "grid" ? "select-open" : "delete").focus({ preventScroll: true });
}

function renderSel() {
  const n = sel.picked.size;
  $("sel-count").textContent = n ? `Đã chọn ${n} ảnh` : "Bấm vào ảnh để chọn";
  $("select-delete").disabled = n === 0;
  for (const list of lists) list.mark();
}

function pickTile(i, range) {
  const add = !sel.picked.has(i);
  const other = range && sel.last !== null ? sel.last : i;
  // Over the shown photos only, so a range picked among liked photos never takes the hidden ones between them.
  const to = seq.rank(Math.max(i, other) + 1);
  for (let k = seq.rank(Math.min(i, other)); k < to; k++) add ? sel.picked.add(seq.at(k)) : sel.picked.delete(seq.at(k));
  sel.last = i;
  renderSel();
}

$("select-open").onclick = () => setSelecting(!sel.on);
$("select-close").onclick = () => setSelecting(false);
$("select-delete").onclick = () => askDelete([...sel.picked].sort((a, b) => a - b));
$("delete").onclick = () => state.current !== null && askDelete([state.current]);

const confirmBox = $("confirm");
const DELETE_KEYS = new Set(["Delete", "Backspace"]);
const FAILED_TEXT = { receiving: "đang được nhận, thử lại sau", failed: "máy tính không cho xóa (xem Terminal)" };
// The epoch and indexes are fixed when the popup opens, so a photo that moved into their place meanwhile is never the one deleted.
let asking = null;

function renderConfirm() {
  const { phase, permanent, what, report } = asking;
  const n = asking.indexes.length;
  const ok = $("confirm-ok");
  $("confirm-title").textContent = report?.title ?? (permanent ? `Xóa vĩnh viễn ${n} ảnh?` : `Chuyển ${n} ảnh vào Thùng rác?`);
  $("confirm-text").textContent =
    report?.text ??
    (permanent
      ? `${what} sẽ bị xóa khỏi thư mục và khỏi mọi máy đang xem.`
      : `${what} sẽ rời khỏi thư mục và khỏi mọi máy đang xem. Vẫn lấy lại được từ Thùng rác của máy tính này.`);
  $("confirm-warn").hidden = !!report || !permanent;
  ok.hidden = !!report;
  ok.disabled = phase === "deleting";
  ok.textContent = phase === "deleting" ? "Đang xóa…" : permanent ? "Xóa vĩnh viễn" : "Chuyển vào Thùng rác";
  ok.classList.toggle("permanent", permanent);
  $("confirm-cancel").textContent = report ? "Đóng" : "Hủy";
  $("confirm-cancel").disabled = phase === "deleting";
}

async function askDelete(indexes) {
  if (indexes.length === 0 || asking) return;
  const n = indexes.length;
  const what = n === 1 && state.photos[indexes[0]] ? state.photos[indexes[0]].name : `${n} ảnh`;
  asking = { epoch: state.epoch, indexes, what, phase: "ask", permanent: false, report: null };
  try {
    asking.permanent = !(await getJson("/api/folder/trash")).trash;
  } catch {
    asking = null;
    return alert("Mất kết nối tới máy chủ.");
  }
  renderConfirm();
  confirmBox.showModal();
}

function reportDelete(title, text) {
  asking.phase = "report";
  asking.report = { title, text };
  renderConfirm();
  // Pressing Esc again and again closes a dialog even while its cancel event is refused.
  if (!confirmBox.open) confirmBox.showModal();
  $("confirm-cancel").focus();
}

$("confirm-ok").onclick = async () => {
  asking.phase = "deleting";
  renderConfirm();
  const { epoch, indexes, permanent } = asking;
  try {
    const r = await fetch("/api/photos/delete", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ epoch, indexes, permanent }) });
    if (r.status === 409) {
      const changed = (await r.json()).error === "trash" ? "Thùng rác của ổ chứa thư mục vừa thay đổi" : "Danh sách ảnh vừa thay đổi (đổi thư mục, hoặc trang khác vừa xóa ảnh)";
      return reportDelete("Chưa xóa ảnh nào", `${changed}. Chọn lại rồi xóa lần nữa.`);
    }
    if (!r.ok) return reportDelete("Chưa xóa ảnh nào", await r.text());
    const { deleted, failed } = await r.json();
    if (failed.length === 0) {
      asking = null;
      confirmBox.close();
      if (sel.on) setSelecting(false);
      return;
    }
    const done = deleted.length ? `Đã ${permanent ? "xóa" : "chuyển vào Thùng rác"} ${deleted.length} ảnh. ` : "";
    const lines = failed.map((f) => `${f.name}: ${FAILED_TEXT[f.reason]}`);
    reportDelete(`Chưa xóa được ${failed.length} ảnh`, `${done}Những ảnh này vẫn ở trong thư mục:\n${lines.join("\n")}`);
  } catch {
    reportDelete("Mất kết nối tới máy chủ", "Không biết ảnh đã được xóa hay chưa. Xem lại lưới ảnh khi trang kết nối lại.");
  }
};
$("confirm-cancel").onclick = () => confirmBox.close();
// Closing in the middle of a delete would lose its report.
confirmBox.addEventListener("cancel", (e) => asking?.phase === "deleting" && e.preventDefault());
confirmBox.addEventListener("close", () => {
  if (asking?.phase !== "deleting") asking = null;
  keepFocus();
});
