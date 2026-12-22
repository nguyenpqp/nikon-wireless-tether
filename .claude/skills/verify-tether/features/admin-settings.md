# Admin settings

On the PC running the program, the gear `Quản trị` gathers the admin tasks:
- **Cài máy ảnh**: step-by-step camera setup for each connection mode, the FTP settings the camera needs, editable and applied live, and the receive folder (change it or retry it).
- **Cài đặt khác**: caps for the thumbnail and preview cache, the current cache size, and clearing it.

Settings are saved to the config file, so they survive a restart. The gear is shown only on loopback.

## Sub-features

- `setup-modes`: `Cùng router Wi-Fi`, `Máy ảnh phát Wi-Fi (Access point)` and `Máy này phát Wi-Fi` switch the instructions, using `aria-pressed`.
- `setup-ftp-save`: the `Sửa cài đặt` (`details#edit`) fields are `User` (`#f-user`), `Password` (`#f-password`), `Cổng FTP (Port)` (`#f-ftp-port`) and the PASV range (`#f-passive-low`/`high`). `Lưu và áp dụng` (`#settings-save`) applies the settings and restarts FTP, and `#settings-note` confirms.
- `setup-ftp-invalid`: a bad value, such as user `anonymous`, a port in the PASV range, or a port that clashes with `share_port`, puts an error under its `data-for` field and saves nothing. An FTP port inside the PASV range shows the error under `ftp.passive_ports`.
- `folder-change`: `Đổi thư mục` (`#change-folder`) opens the folder dialog. The viewer switches to the new folder, and `last_dir` is saved.
- `cache-show`: `Cài đặt khác` shows the file count and size for thumbnails and previews (`#cache-box`).
- `cache-clear`: `Xóa ảnh thu nhỏ và xem trước` (`#cache-clear`) empties `state/cache` at once, with no confirmation. Photos re-render when they are asked for again.
- `cache-caps`: `#f-preview-cache` (100–1024 MB) and `#f-thumb-cache` (32–512 MB) are saved with `#other-save`. `#other-note` reads `Đã lưu.`
- `cache-open`: `Mở thư mục cache` reveals the folder in Finder. Here that is stubbed into `evidence/opened.log`.
- `admin-unsaved`: closing a dialog with unsaved changes asks first, in `#confirm`. `#confirm-ok` drops them.
- `admin-loopback`: requests from other machines get `403`, and album pages show no gear.

## How to get to it (user POV)

- On the PC's browser, click the gear `Quản trị` (`#admin-open`) to open `menu "Quản trị"`, then choose menuitem `Cài máy ảnh` or `Cài đặt khác`.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch with FTP on, used for this feature only. The drive leaves another FTP user and another receive folder behind.

Steps:

- **Proven journey.** Run `T browse <RUN> admin-settings .claude/skills/verify-tether/drives/admin-settings.mjs`. It covers every sub-feature:
  1. Switches the three connection modes, and compares `#v-port` and `#v-user` with the run.
  2. Saves the user `verify2`. `config.json` has it, FTP accepts it, and FTP refuses `verify`.
  3. Enters `share_port` as the FTP port, then the user `anonymous`. Both are refused, and `config.json` is unchanged.
  4. Changes the folder through the stubbed dialog. The grid and `last_dir` follow.
  5. In `Cài đặt khác`: a refused and an accepted limit, clearing (both counts read `0 ảnh`), thumbnails made again after a reload, and `opened.log`.
  6. Requests the admin page with `X-Forwarded-For`, as a proxy would, and gets `403`. A request from another machine is not driven.

## Gotchas

- **Do not change `http_port`** from the page. The page moves to the new port, `run.json` goes stale, and `T doctor` then fails its port check. If a journey needs it, record the new port by hand and say so.
- After you save FTP settings, `tv upload` still uses `run.json`'s user and password. Use `ftplib` directly with the new credentials.
- `T doctor` checks that `/api/folder` `path` equals `state/photos`, so it fails after `folder-change`. That is expected for the rest of that run.
- The FTP and album ports bind `0.0.0.0`. Leave the password unchanged, or set a non-guessable one, while the run is up.
- `Mở thư mục cache` and `Mở thư mục` never open Finder here. Proof is a line in `evidence/opened.log`. Finder itself is unverified.
