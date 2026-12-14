# Admin settings

On the PC running the program, the gear `Quản trị` gathers the admin tasks:
- **Cài máy ảnh**: step-by-step camera setup for each connection mode, the FTP settings the camera needs, editable and applied live, and the receive folder (change it or retry it).
- **Cài đặt khác**: caps for the thumbnail and preview cache, the current cache size, and clearing it.

Settings are saved to the config file, so they survive a restart. The gear is shown only on loopback.

> Status: written from `index.html`, the JS and `docs/` on 2026-12-14, **not yet driven**. The first run that drives it confirms or corrects each handle here, then deletes this line.

## Sub-features

- `setup-modes`: `Cùng router Wi-Fi`, `Máy ảnh phát Wi-Fi (Access point)` and `Máy này phát Wi-Fi` switch the instructions, using `aria-pressed`.
- `setup-ftp-save`: the `Sửa cài đặt` (`details#edit`) fields are `User` (`#f-user`), `Password` (`#f-password`), `Cổng FTP (Port)` (`#f-ftp-port`) and the PASV range (`#f-passive-low`/`high`). `Lưu và áp dụng` (`#settings-save`) applies the settings and restarts FTP, and `#settings-note` confirms.
- `setup-ftp-invalid`: a bad value, such as user `anonymous`, a port in the PASV range, or a port that clashes with `share_port`, puts an error under its `data-for` field and saves nothing.
- `folder-change`: `Đổi thư mục` (`#change-folder`) opens the folder dialog. The viewer switches to the new folder, and `last_dir` is saved.
- `cache-show`: `Cài đặt khác` shows the file count and size for thumbnails and previews (`#cache-box`).
- `cache-clear`: `Xóa ảnh thu nhỏ và xem trước` (`#cache-clear`), after confirming, empties `state/cache`. Photos re-render when they are asked for again.
- `cache-caps`: `#f-preview-cache` (100–1024 MB) and `#f-thumb-cache` (32–512 MB) are saved with `#other-save`.
- `cache-open`: `Mở thư mục cache` reveals the folder in Finder. Here that is stubbed into `evidence/opened.log`.
- `admin-loopback`: requests from other machines get `403`, and album pages show no gear.

## How to get to it (user POV)

- On the PC's browser, click the gear `Quản trị` (`#admin-open`) to open `menu "Quản trị"`, then choose menuitem `Cài máy ảnh` or `Cài đặt khác`.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch with FTP on.
- For `folder-change`, a target folder outside the user's Pictures, and `T pick-folder <RUN> <dir>` run first.

Steps:

- **Open setup.** Click `Quản trị`, then menuitem `Cài máy ảnh`. Dialog `#setup` opens. In router mode, the instructions show this run's `ftp_port` and user `verify`.
- **Save FTP settings.** Open `details#edit` (summary `Sửa cài đặt`). Fill `#f-user` with `verify2`, and leave the password. Click `Lưu và áp dụng`. `#settings-note` confirms, and `state/config.json` now has `"user": "verify2"`. `ftplib` login as `verify2` / `run.password` succeeds, and login as `verify` gets `530`.
- **Invalid value.** Set `#f-ftp-port` to `run.share_port` and save. The field's error (`[data-for="ftp.port"]`) says it clashes, and `config.json` is unchanged.
- **Change folder.** Run `T pick-folder <RUN> <dir>`, then click `Đổi thư mục`. `/api/folder` `path` becomes `<dir>`. The grid shows that folder's photos. `evidence/dialog.log` has the entry, and `state/config.json` has `last_dir: <dir>`.
- **Clear the cache.** Open `Cài đặt khác`. `#cache-box` shows a non-zero count after the grid has loaded. Click `Xóa ảnh thu nhỏ và xem trước`, then `#confirm-ok`. The numbers drop, and `state/cache/thumbs` is empty or near-empty. Reload: the thumbnails render again.

## Gotchas

- **Do not change `http_port`** from the page. The page moves to the new port, `run.json` goes stale, and `T doctor` then fails its port check. If a journey needs it, record the new port by hand and say so.
- After you save FTP settings, `tv upload` still uses `run.json`'s user and password. Use `ftplib` directly with the new credentials.
- `T doctor` checks that `/api/folder` `path` equals `state/photos`, so it fails after `folder-change`. That is expected for the rest of that run.
- The FTP and album ports bind `0.0.0.0`. Leave the password unchanged, or set a non-guessable one, while the run is up.
- `Mở thư mục cache` and `Mở thư mục` never open Finder here. Proof is a line in `evidence/opened.log`. Finder itself is unverified.
