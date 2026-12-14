# Album sharing

On the PC, the admin can share any folder as an album, each with its own link:
- **Trong nhà** (same Wi-Fi) is `http://<LAN IP>:<share_port>/a/<code>/`.
- **Ở xa** goes through Tailscale Funnel, `https://<node>.ts.net/a/<code>/`.

Family members open the link and see the same viewer, without admin controls. Albums can be paused, renamed, given a new link, or removed at any time.

> Status: written from `index.html`, the JS and `docs/` on 2026-12-14, **not yet driven**. The first run that drives it confirms or corrects each handle here, then deletes this line.

## Sub-features

- `share-on`: `Bật chia sẻ` (`#share-toggle`) starts the album port and shows the links. `Tắt chia sẻ` stops it.
- `album-add`: `Thêm album…` (`#album-add`) opens the folder dialog, and the picked folder becomes an album row.
- `album-view`: the Trong nhà link opens the album. It shows the album's photos, there is no `Quản trị` gear, and `/api/folder` returns `album: true`.
- `album-live`: a photo uploaded to the receive folder appears on an open album page of that folder.
- `album-off-on`: `Tắt album "<name>"` makes the open album page show the paused page. `Bật album` restores it, with the same link.
- `album-rename`: renaming the album (textbox `Tên album`) updates the open album's title through `album-renamed`.
- `album-relink`: `Đổi link`, after confirming, invalidates the old code, which now gets `403`.
- `album-remove`: removing an album drops the row, and the link stops working.
- `album-missing`: when an album's folder is gone, the row gets class `album missing` with `Thử lại`/`Chọn thư mục khác`, and the gear gets its red dot (ancestor class `albums-missing`).
- `share-port`: `Đổi cổng` (`#f-share-port`, `#share-port-save`) moves the album port.

## How to get to it (user POV)

- `Quản trị` → `Chia sẻ album` opens dialog `#share`, titled `Chia sẻ album cho gia đình`.
- A family member opens the link they were sent: it is printed under `Trong nhà (cùng Wi-Fi với máy này)`, and there is a `Chép link` button.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch.
- A second folder with photos exists for the album, e.g. `mkdir /path/fam && cp state/photos/SEED_000*.JPG /path/fam/`. Put it under the run's `evidence/` or the scratchpad, never in the user's Pictures.
- Before clicking `Thêm album…` or `Chọn thư mục khác`, run `T pick-folder <RUN> /path/fam`.

Steps:

- **Turn sharing on.** Open `Quản trị` → menuitem `Chia sẻ album`. Click `Bật chia sẻ`. The button now reads `Tắt chia sẻ`. `T api <RUN> GET /api/admin/share` shows `"on": true, "listening": true, "port": <share_port>`. `lsof` shows the run pid listening on `share_port`. `state/tailscale.json` `calls` lists `funnel --bg … <share_port>`, which proves the fake CLI was used, not the real one.
- **Add an album.** Run `T pick-folder`, then click `Thêm album…`. A row appears showing `/path/fam · 3 ảnh`. `evidence/dialog.log` records `dialog opened … -> /path/fam`. `state/config.json` gains the album.
- **Open the family link.** Read the `a` under `Trong nhà (cùng Wi-Fi với máy này)`. In a new page (`page.context().newPage()`), `goto(href)`. Expect tiles for the album's photos, no `button "Quản trị"`, and `/api/folder` returning `album: true`.
- **Live in the album.** Add the receive folder itself as an album. It gets the badge `Thư mục nhận ảnh`. With its album page open, run `T upload`. The tile appears there too.
- **Pause and restore.** On the admin page, click `Tắt album "<name>"`. The album page reloads into the paused page within about 10 s, or at once through `/events`. Click `Bật album "<name>"`. The same URL shows photos again.
- **Change link.** Click `Đổi link`, and confirm in `#confirm` (`#confirm-ok`). The old URL now returns 403 with a page asking for a link, and the new link shown works.

## Gotchas

- The fake Tailscale makes the `Ở xa (qua Internet)` link show `https://verify.tail0000.ts.net/a/<code>/`. That host does not exist. **Never navigate to it.** Real Funnel behavior, a public reachability check, and the relay's speed stay unverified here. They were last verified by hand on 2026-11-19.
- Native dialogs are stubbed. Without `T pick-folder`, the stub answers "cancel", and nothing changes. That is correct cancel behavior, not a failure.
- The album port binds `0.0.0.0`, so during the run the album is reachable from the LAN. The verify instance uses its own codes and folders.
- The LAN IP in the Trong nhà link comes from the machine's interfaces. If the Mac has no LAN address, no in-house link shows. Use `http://127.0.0.1:<share_port>/a/<code>/` and report that the in-house URL itself was not exercised.
- Mobile Safari and Android Chrome, which family members actually use, are not covered by Firefox.
