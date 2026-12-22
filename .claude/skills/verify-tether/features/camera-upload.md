# Camera upload

When the camera finishes sending a JPEG over FTP, the original is saved unchanged in the receive folder. Within moments it appears as a tile in every open viewer, with no reload. Photos are ordered by capture time, so a photo just taken is the newest tile. The admin page shows that the camera connected and when it last sent a photo.

## Sub-features

- `upload-live`: a new tile appears in the open grid and `#count` goes up by one. With the liked filter on, neither happens.
- `upload-original`: the file in `state/photos` has the same byte count that was sent.
- `upload-thumb`: the new tile's thumbnail loads, from `GET /thumbs/<name>`.
- `upload-status`: the camera state goes from `none` to `connected`, then `idle` after logout. The bar reads `Gửi lần cuối HH:MM`.
- `upload-follow`: in single view at the newest photo, not zoomed, the view moves to the new photo. On an older photo the view stays, and the button `#live` changes from `Đang ở ảnh mới nhất` (disabled) to `Có ảnh mới, bấm để xem`, which opens the new photo.
- `upload-login-failed`: a wrong user or password shows `login_failed` in Cài máy ảnh, naming which field was wrong. The answer takes about 3 s.
- `upload-cut`: a photo that arrives cut is deleted and never listed, although the camera got `226`. A photo with extra bytes after its picture is kept and listed at once.

## How to get to it (user POV)

- Press the shutter with Auto upload on. This harness stands in with `T upload`, which uses the same FTP login + PASV + STOR.
- The user watches the viewer at `http://localhost:<port>/`, or an album link to the receive folder.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch with FTP on, and `T doctor <RUN>` OK.

Steps:

- **Proven journey.** Run `T browse <RUN> camera-upload .claude/skills/verify-tether/drives/camera-upload.mjs`. It covers every sub-feature except `connected` and `upload-cut`:
  1. Uploads a photo with the grid open, then checks the tile, its thumbnail, `#count`, the size on disk against the size sent, `/api/photos?name=`, and `camera.state` `idle` with a `last_sent`.
  2. Follows an upload in single view, then stays on an older photo until `Có ảnh mới, bấm để xem` is clicked.
  3. Reads `#camera-text` and `#camera-photo` in `Cài máy ảnh`, then logs in with a wrong password.
- **Connected.** Keep a Python `ftplib` session logged in. `#camera-status[data-state="connected"]`, and the bar reads `Máy ảnh đang gửi`. Driven by hand on 2026-12-22.
- **Cut photo.** Send the first bytes of a JPEG with `ftplib` `storbinary`. It answers `226`, and the file is gone from `state/photos`. Driven by hand on 2026-12-22.

## Gotchas

- `--file` with an old photo inserts it at its capture time, so it is not the newest tile. Generated photos have no capture time and use the arrival time.
- Ten failed logins lock the address out for 10 minutes. Do not loop the wrong-password step.
- The page opens in single view on this computer. In that case, tiles are in `#strip`, not `#grid`.
- Each `tv upload` logs in and out, so the state you'll see afterwards is `idle`, not `connected`. To see `connected`, keep an `ftplib` session open while you look.
- Generated fixtures are 1200×800, about 100 KB. For timing or smoothness claims, use `--file` with real 24 MP Z5II/Z6III JPEGs.
- The real camera's Wi-Fi, its profile, and router or AP modes are not exercised. FTP on loopback proves the server side only.
