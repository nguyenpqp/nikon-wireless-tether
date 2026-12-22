# Album sharing

On the PC, the admin can share any folder as an album, each with its own link:
- **Trong nhà** (same Wi-Fi) is `http://<LAN IP>:<share_port>/a/<code>/`.
- **Ở xa** goes through Tailscale Funnel, `https://<node>.ts.net/a/<code>/`.

Family members open the link and see the same viewer, without admin controls. Albums can be paused, renamed, given a new link, or removed at any time.

## Sub-features

- `share-on`: `Bật chia sẻ` (`#share-toggle`) starts the album port and shows the links. `Tắt chia sẻ` stops it.
- `album-own`: the receive folder always has an album, listed first with the badge `Thư mục nhận ảnh`. It has no `Xóa album`, and adding the folder again is refused.
- `album-add`: `Thêm album…` (`#album-add`) opens the folder dialog, and the picked folder becomes an album row.
- `album-view`: the Trong nhà link opens the album. It shows the album's photos, there is no `Quản trị` gear, and `/api/folder` returns `album: true`.
- `album-live`: a photo uploaded to the receive folder appears on an open album page of that folder.
- `album-off-on`: `Tắt album "<name>"` makes the open album page show `Album đang tạm tắt`. `Bật album` restores it, with the same link.
- `album-rename`: renaming the album (textbox `Tên album`) updates the open album's title through `album-renamed`.
- `album-relink`: `Đổi link`, after confirming, invalidates the old code, which now gets `403` and the page `Link này không dùng được nữa`.
- `album-remove`: removing an album drops the row, and the link stops working.
- `album-missing`: when an album's folder is gone, the row gets class `album missing` with `Thử lại`/`Chọn thư mục khác`, and the gear gets its red dot (`body` class `albums-missing`).
- `share-port`: `Đổi cổng` (`#f-share-port`, `#share-port-save`) moves the album port.

## How to get to it (user POV)

- `Quản trị` → `Chia sẻ album` opens dialog `#share`, titled `Chia sẻ album cho gia đình`.
- A family member opens the link they were sent: it is printed under `Trong nhà (cùng Wi-Fi với máy này)`, and there is a `Chép link` button.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch.
- A second album needs a folder with photos. Put it in the run's `state/`, never in the user's Pictures, and run `T pick-folder <RUN> <dir>` before clicking `Thêm album…` or `Chọn thư mục khác`.

Steps:

- **Proven journey.** Run `T browse <RUN> album-sharing .claude/skills/verify-tether/drives/album-sharing.mjs`. It covers every sub-feature except `Chọn thư mục khác` on a missing album:
  1. Turns sharing on. `/api/admin/share` says `on` and `listening`, and `state/tailscale.json` has the `funnel --bg` call, which proves that the fake CLI was used.
  2. Adds the album `fam` and opens its Trong nhà link. Tries to add the receive folder again. Uploads a photo and sees it on the receive folder's album page.
  3. Pauses and restores, renames, changes the link, and checks what the open album page shows each time.
  4. Renames the folder away and back with `Thử lại`, moves the port, removes the album, and turns sharing off.

## Gotchas

- The fake Tailscale makes the `Ở xa (qua Internet)` link show `https://verify.tail0000.ts.net/a/<code>/`. That host does not exist. **Never navigate to it.** Real Funnel behavior, a public reachability check, and the relay's speed stay unverified here. They were last verified by hand on 2026-11-19.
- `Đổi link` and `Xóa album` ask with the browser's own `confirm`, not with `#confirm`. Playwright dismisses it by default, so call `page.once("dialog", (d) => d.accept())` before the click.
- A new name is saved when the field loses focus. Press `Tab`, then find the row by its path, because button names contain the album's name.
- A paused album page comes back by itself within about 10 s. A page whose link was changed does not.
- Folder dialogs are stubbed. Without `T pick-folder`, the stub answers "cancel", and nothing changes. That is correct cancel behavior, not a failure.
- The album port binds `0.0.0.0`, so during the run the album is reachable from the LAN. The verify instance uses its own codes and folders.
- The LAN IP in the Trong nhà link comes from the machine's interfaces. If the Mac has no LAN address, no in-house link shows. Use `http://127.0.0.1:<share_port>/a/<code>/` and report that the in-house URL itself was not exercised.
- Mobile Safari and Android Chrome, which family members actually use, are not covered by Firefox.
