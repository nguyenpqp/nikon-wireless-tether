# Folder sync

The receive folder is the source of truth. JPEGs copied into it by hand appear in the viewer, and files deleted or renamed outside the program disappear, within about 1 to 2 seconds. The page has no delete button. If the folder itself disappears, the program stops FTP. Cài máy ảnh then offers **Thử lại** and **Đổi thư mục**.

> Status: written from `index.html`, the JS and `docs/` on 2026-12-14, **not yet driven**. The first run that drives it confirms or corrects each handle here, then deletes this line.

## Sub-features

- `sync-add`: a JPEG copied into `state/photos` appears as a tile, and the count goes up.
- `sync-delete`: deleting a file removes its tile, and `photos-deleted` reaches every open stream.
- `sync-missing`: when the folder is moved away, the camera state is `folder_missing`, a red dot appears on the gear (an ancestor of `#admin-open` gets class `folder-missing`), FTP stops, and the list is empty.
- `sync-retry`: after the folder is restored, `Thử lại` (`#retry-folder`) brings the photos back and FTP restarts.
- `sync-non-jpeg`: non-JPEG files such as `notes.txt` never show.

## How to get to it (user POV)

- The user drags photos into the folder in Finder, or deletes them there.
- The folder is renamed or the drive is unplugged. The user opens `Quản trị` → `Cài máy ảnh` and clicks `Thử lại`.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch, `T doctor <RUN>` OK, and the viewer open in grid view.

Steps:

- **Add by hand.** In a drive, use `execFileSync("cp", [<some.jpg>, ctx.run.photos + "/HAND_0001.JPG"])`. Wait for `button.thumb[title="HAND_0001.JPG"]` (5 s timeout). `#count` goes up.
- **Delete by hand.** Use `fs.unlinkSync(ctx.run.photos + "/SEED_0002.JPG")`. Wait until `button.thumb[title="SEED_0002.JPG"]` has count 0, then check `#count`.
- **Folder missing.** Use `fs.renameSync(ctx.run.photos, ctx.run.photos + ".away")`. `document.querySelector(".folder-missing #admin-open")` is non-null, which is the red dot on the gear. Open `Cài máy ảnh`. Expect `#retry-folder` to be visible, `#camera-text` to start with `Không thấy thư mục nhận ảnh`, and `T api <RUN> GET /api/folder` to show `"missing": true`.
- **Retry.** Rename the folder back, then click `Thử lại`. The tiles return. `/api/admin/status` leaves `folder_missing`. `T doctor` lists the FTP port again.

## Gotchas

- `T doctor` reports the folder as `MISSING` while it is renamed away, and its FTP check fails. That is expected during `sync-missing`, and it is not a broken instance.
- Use `fs.renameSync` or `mv`, not deletion, to make the folder go missing. Otherwise you lose the seeds you need for `sync-retry`.
- Watcher latency is about 1 to 2 s. Wait on the DOM, never use a fixed sleep.
