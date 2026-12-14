# Camera upload

When the camera finishes sending a JPEG over FTP, the original is saved unchanged in the receive folder. Within moments it appears as the newest tile in every open viewer, with no reload. The admin page shows that the camera connected and when it last sent a photo.

## Sub-features

- `upload-live`: a new tile appears in the open grid and `#count` goes up by one.
- `upload-original`: the file in `state/photos` has the same byte count that was sent.
- `upload-thumb`: the new tile's thumbnail loads, from `GET /thumbs/<name>`.
- `upload-status`: the camera state goes from `none` to `connected`, then `idle` after logout. The bar reads `Gửi lần cuối HH:MM`.
- `upload-follow`: in single view at the newest photo, the view moves to the new photo. Elsewhere, the button "Đang ở ảnh mới nhất" becomes available.
- `upload-login-failed`: a wrong user or password shows `login_failed` in Cài máy ảnh, naming which field was wrong.

## How to get to it (user POV)

- Press the shutter with Auto upload on. This harness stands in with `T upload`, which uses the same FTP login + PASV + STOR.
- The user watches the viewer at `http://localhost:<port>/`, or an album link to the receive folder.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch with FTP on, and `T doctor <RUN>` OK.

Steps:

- **Proven journey.** Run `T browse <RUN> camera-upload .claude/skills/verify-tether/drives/camera-upload.mjs`. It covers `upload-live`, `upload-original`, `upload-thumb` and the API side of `upload-status`. It does this:
  1. Opens the viewer and clicks `Lưới ảnh`.
  2. Expects 3 tiles and `#count` reading `3 ảnh`.
  3. Runs `tv upload --name VERIFY_n.JPG`.
  4. Waits for `#grid button.thumb[title="VERIFY_n.JPG"]` and for `#count` to read `4 ảnh`.
  5. Checks that the tile `img` decoded, that the file exists in `state/photos`, that `/api/photos?name=` lists it, and that `/api/admin/status` reports `idle` with a `last_sent`.
- **Status text.** After an upload, the bar shows `Gửi lần cuối HH:MM` next to `img "Máy chủ: đã kết nối"`. Open `Quản trị` → `Cài máy ảnh`: `#camera-text` reads `Máy ảnh đã ngắt kết nối. Lần đăng nhập cuối từ 127.0.0.1 …`, and `#camera-photo` names the newest photo.
- **Follow newest.** Click `Xem từng ảnh`, then press `End`, then upload. `#filename` becomes the new name.
- **Wrong password.** Use Python `ftplib` with `login("verify", "wrong")` against `ftp_port`. Expect `530`. `#camera-status[data-state="login_failed"]`, and `#camera-text` contains `Password`.

## Gotchas

- The page may open in single view. In that case, tiles are in `#strip`, not `#grid`.
- Each `tv upload` logs in and out, so the state you'll see afterwards is `idle`, not `connected`. To see `connected`, keep an `ftplib` session open while you look.
- Generated fixtures are 1200×800, about 100 KB. For timing or smoothness claims, use `--file` with real 24 MP Z5II/Z6III JPEGs.
- The real camera's Wi-Fi, its profile, and router or AP modes are not exercised. FTP on loopback proves the server side only.
