# Folder sync

The receive folder is the source of truth. JPEGs copied into it by hand appear in the viewer, and files deleted or renamed outside the program disappear, within about 1 to 2 seconds. A photo with extra bytes after its picture takes about a minute, and a cut photo is not listed. The page has no delete button. If the folder itself disappears, the program stops FTP. Cài máy ảnh then offers **Thử lại** and **Chọn thư mục khác**.

## Sub-features

- `sync-add`: a JPEG copied into `state/photos` appears as a tile, and the count goes up.
- `sync-delete`: deleting a file removes its tile, and `photos-deleted` reaches every open stream.
- `sync-trailing`: a photo with bytes after its end marker appears once it has been unchanged for 60 s, because it could still be arriving. A cut photo stays on disk, unlisted.
- `sync-missing`: when the folder is moved away, the camera state is `folder_missing`, a red dot appears on the gear (`body` gets class `folder-missing`), FTP stops, and the list is empty.
- `sync-retry`: after the folder is restored, `Thử lại` (`#retry-folder`) brings the photos back and FTP restarts.
- `sync-non-jpeg`: non-JPEG files such as `notes.txt` never show.

## How to get to it (user POV)

- The user drags photos into the folder in Finder, or deletes them there.
- The folder is renamed or the drive is unplugged. The user opens `Quản trị` → `Cài máy ảnh` and clicks `Thử lại`.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch, and `T doctor <RUN>` OK.

Steps:

- **Proven journey.** Run `T browse <RUN> folder-sync .claude/skills/verify-tether/drives/folder-sync.mjs`. It takes about 75 s and covers every sub-feature:
  1. Copies `HAND_0001.JPG` in and deletes `SEED_0002.JPG`.
  2. Copies in `notes.txt`, a cut photo, and a photo with bytes after its end. Only the last one is listed, after a minute.
  3. Renames the folder away. Checks the red dot, `#empty`, `#camera-text`, `#retry-folder`, `#change-folder` reading `Chọn thư mục khác`, and `"missing": true` from `/api/folder`.
  4. Renames it back and clicks `Thử lại`. The photos return, and `camera.state` in `/api/admin/status` is `none`.

## Gotchas

- `T doctor` reports the folder as `MISSING` while it is renamed away, and its FTP check fails. That is expected during `sync-missing`, and it is not a broken instance.
- Use `fs.renameSync` or `mv`, not deletion, to make the folder go missing. Otherwise you lose the seeds you need for `sync-retry`.
- `Thử lại` and a restart list every photo that is more than a minute old without checking it, a cut one too. Delete the cut photo before `sync-retry`, or expect it in the count.
- Renaming the folder back is not enough. It stays missing until `Thử lại`.
- Watcher latency is about 1 to 2 s. Wait on the DOM, never use a fixed sleep.
