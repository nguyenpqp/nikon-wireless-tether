---
name: verify-tether
description: Launch and drive an isolated Nikon Tether instance (tether.py: FTP receiver + browser viewer/admin page + album links) to prove a change works the way a user sees it. Sends photos over real FTP like the camera, drives the viewer in Playwright Firefox, captures screenshots/ARIA/steps logs as evidence. Use whenever a change to app/ or app/static/ needs proof in the real app, not just unit tests.
---

# Verify Nikon Tether

The app is one Python process (`tether.py`) that serves three surfaces:

- **FTP** (default 2121 + PASV range): the camera uploads JPEGs here. This is the input side.
- **Viewer / admin page** on `http://localhost:<http_port>/` (default 8080): one page (`app/static/index.html`). It is the admin page only from loopback with `Host: localhost` or an IP. This is the primary surface and what this skill drives.
- **Album links** on `<share_port>` (default 8090), `/a/<code>/`: the same page for family members, read-only plus likes.

The UI is in Vietnamese. Handles below are the literal strings the page uses.

## Never touch the user's own instance

The user runs this app for real, with a live Tailscale Funnel pointing at their album port. A plain `python tether.py` run would:
- read and write `~/.nikon-tether.json` (their FTP password, folder, albums, ports),
- render into the repo's `cache/` (shared with their instance; "Xóa ảnh thu nhỏ" would wipe it),
- run the real `tailscale` CLI when sharing is turned on, which re-points their public Funnel,
- open native folder dialogs and Finder windows.

So **only ever launch through `tv launch`**. Its scaffolding launcher, `scripts/serve.py`, runs the real `tether.main` and swaps exactly these five things: config path, cache dir, Tailscale (→ `tests/fake_tailscale.py`), `choose_folder` (→ answers from `tv pick-folder`) and `open_folder` (→ written to `evidence/opened.log`). It also uses random free ports, so it runs alongside the user's instance and alongside other verify runs. Never drive `localhost:8080`, and never drive a pid you didn't launch.

Each stub was observed working on 2026-12-14:
- `tether.py:261` is the only place `Tailscale()` is constructed.
- `share/on` left `funnel --bg --yes --https=443 <share_port>` in `state/tailscale.json` `calls`.
- `folder/choose` wrote `evidence/dialog.log` and moved `/api/folder` `path`. With no answer queued, the stub answered `cancel`.
- `folder/open` wrote `evidence/opened.log`.
- `~/.nikon-tether.json` and the repo's `cache/` were unchanged by the runs.

If you change `serve.py` or how tether wires these in, prove each stub again the same way before trusting it.

## Helpers

All of these are in `.claude/skills/verify-tether/scripts/` and run from the repo root. `tv` runs `tv.py` with the app's `.venv` Python, which it needs for Pillow and the repo's JPEG fixture.

```
T=.claude/skills/verify-tether/scripts/tv
$T launch [--seed N] [--no-ftp]          # prints run.json, ends with "READY run=<RUN>"
$T doctor <RUN>                          # read-only health + isolation check, "DOCTOR OK"
$T upload <RUN> [--count N | --name X.JPG | --file real.jpg ...]   # FTP login + PASV + STOR, like the camera
$T browse <RUN> <feature> <drive.mjs> [--headed]                   # Playwright Firefox drive, evidence/<feature>/
$T api <RUN> GET|POST <path> [json]      # viewer port with the admin page's Origin/Content-Type (setup + side-effect reads only)
$T pick-folder <RUN> <path>              # the NEXT folder dialog answers <path>; without it the dialog "cancels"
$T stop <RUN>                            # SIGTERM what launch started, delete state/, keep evidence/
```

Each run lives in `.nstack/verify-tether/<RUN>/`, which is gitignored:
- `run.json` has the pid, `viewer` URL, `http_port`, `ftp_port`, `passive`, `share_port`, FTP `user`/`password` (`verify` / a random `v########` per run), the `photos` dir, and the sha of the real config at launch.
- `server.log` is the app's stdout/stderr.
- `state/` is scratch and is deleted by `stop`. It holds `photos/` (the receive folder), `cache/`, `config.json`, `tailscale.json` (fake CLI state), `browser-profile/`, and `dialog-answer`.
- `evidence/` survives `stop`. It holds `<feature>/` dirs, `dialog.log`, `opened.log`, and a copy of `server.log`.

## Launch

```
.claude/skills/verify-tether/scripts/tv launch            # 3 seeded photos SEED_0001..0003.JPG, FTP on
```

What it does:
- Creates the run dir and seeds the photos, using `tests.support.make_jpeg`: EXIF says NIKON Z5_2, 1/250 s, f/2.8, ISO 400, 50 mm.
- Writes a "Running" fake-Tailscale state.
- Starts `serve.py -- --dir <state/photos> --no-dialog --http-port P --share-port P --ftp-port P --passive-ports A-B --user verify --password <random per run>`.
- Waits until the app prints `Đã có N ảnh trong thư mục.` and `GET /api/folder` returns `local: true`.

Exit 0 plus `READY run=<RUN>` means the instance is usable. `--no-ftp` launches viewer-only mode, where the camera status reads `ftp_off` and the folder can't be changed.

Prerequisites, already true on this machine:
- `.venv` exists. In a git worktree, link the main checkout's, as `CLAUDE.md` shows. In the main checkout, build it with `python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt`. Never run `./run.command` for this, since it also starts the user's real instance.
- `node` is on PATH.
- The first `tv browse` installs `playwright@1.65.1` into `.nstack/verify-tether/node/`. That version matches the Firefox build (1572) already in `~/Library/Caches/ms-playwright`.

## Doctor

Run `tv doctor <RUN>` first, and again whenever anything looks off. It is read-only and checks that:
- the pid is alive and is this run's `serve.py`,
- that pid listens on the run's HTTP and FTP ports,
- `/api/folder` reports `local: true` and `path` equal to this run's `state/photos`,
- `server.log` has the `VERIFY: ... tailscale=fake:` line,
- `~/.nikon-tether.json` is byte-identical to its state at launch,
- the FTP port answers `220`.

It also prints the camera state and the number of files in the folder. Any `PROBLEM:` means stop driving it. If the problem is that the real config changed, also stop the run and tell the user.

## Drive

**Browser.** Write a drive module and run it with `tv browse`. The Playwright MCP plugin does **not** work here: it wants Google Chrome, which is not installed. Shape of a drive module:

```js
export default async ({ page, ctx }) => {
  await page.goto(ctx.viewer);                                  // http://localhost:<port>/  (admin page)
  ctx.step("what the user does");                               // -> steps.log
  await page.getByRole("button", { name: "Lưới ảnh" }).click();
  ctx.expect(cond, "what this proves");                        // PASS/FAIL line; any FAIL -> exit 1
  await ctx.shot("name"); await ctx.aria("name");              // evidence/<feature>/name.png / .aria.yml
};
```

`ctx.run` is `run.json`. `ctx.tv("upload", "--name", "A.JPG")` runs a helper on this run, which puts the camera action inside the same timeline, and `ctx.until(what, fn, ms)` polls until `fn` is truthy and records PASS or FAIL. `drives/` has one proven drive per feature. Run the matching one first, on a fresh launch, and extend it when the feature changes. Save a one-off drive as `.nstack/verify-tether/<RUN>/evidence/<feature>/drive.mjs`, so the script survives next to its proof. Pass `--headed` to watch.

**Stable handles** (from `app/static/index.html`; prefer role + Vietnamese name):
- **Top bar:**
  - `button "Xem từng ảnh"` (`#mode-single`) and `button "Lưới ảnh"` (`#mode-grid`), inside group `Kiểu xem`. The key `g` toggles between them.
  - `#count` shows `"<n> ảnh"`, or `"<n> ảnh đã thích"` while filtering.
  - `button "Chỉ xem ảnh đã thích"` (`#liked-only`) is hidden until something is liked.
  - `button "Quản trị"` (`#admin-open`) is the gear, shown only on the admin page.
  - The folder name is a button, e.g. `button "photos"`.
- **Tiles:** `button.thumb[title="<file name>"]`, with `.liked`, `.sel` and `.got` (downloaded) classes and a `.thumb-heart` span. In grid view they are in `#grid`. In single view they are in the side strip `#strip` (`nav "Danh sách ảnh"`). **The page can open in single view**, so click `Lưới ảnh` before looking in `#grid`.
- **Single photo:**
  - `#filename` shows the file name.
  - Buttons: `"Thích"` (`#like`, uses `aria-pressed`, named `"Bỏ thích"` once liked), `"Thông tin ảnh"` (`#info-toggle`, opens `#details` with `#exposure`/`#meta`), and `"Đóng, về lưới ảnh"` (`#close`, only for a photo opened from the grid). The link `"Tải ảnh về"` (`#download`) shows on album pages only.
  - Keys: ArrowLeft (newer), ArrowRight (older), `End` (newest), `+` `-` `0` `1` (zoom), `i` (info), `Escape`.
- **Admin menu** (`menu "Quản trị"`), with menuitems:
  - `Cài máy ảnh` (`#setup-open`) opens dialog `#setup`.
  - `Chia sẻ album` (`#share-open`) opens dialog `#share`.
  - `Cài đặt khác` (`#other-open`) opens dialog `#other`.
- **Data the page reads** (all relative URLs, so the same paths work under `/a/<code>/`): `GET /api/photos?limit=&before=`, `GET /api/photos?name=X`, `GET /api/photos/<name>` (EXIF), `GET /api/folder`, and `/events` (SSE).

**Camera side.** `tv upload` is the real camera protocol: FTP login, PASV, STOR into `/`. `--file` sends real JPEGs. Use real 24 MP photos whenever smoothness or decode timing is the point, because the generated 1200×800 fixtures hide jank.

## Evidence

A proof is `evidence/<feature>/` containing:
- `steps.log`: every STEP, PASS and FAIL line, plus any console or page errors,
- a before and an after screenshot,
- an ARIA snapshot of the end state,
- the drive script.

Standards:
- Exercise the user's path: FTP upload for the camera, clicks and keys for the viewer. `tv api` is for setup and for reading side effects, never for proving that a UI control works.
- Capture the action and its result. Show the state before and after, not just the final screen.
- Verify side effects alongside the screen: the file in `state/photos`, `/api/photos` totals, `config.json` in `state/` for saved settings, `dialog.log`/`opened.log` for dialog and Finder actions, and `server.log` lines.
- The stubs replace only OS boundaries: the folder dialog, Finder, and the Tailscale CLI. Anything behind those boundaries stays **unverified** in this harness and must be reported that way: the native dialog UI, the real Funnel and `https://*.ts.net` reachability, and Finder opening.
- Firefox only. Safari, iOS and Android browsers, which family members use for album links, are not covered.

## Cleanup

```
.claude/skills/verify-tether/scripts/tv stop <RUN>
```

- It sends SIGTERM to the pid in `run.json` (never by name). `serve.py` turns that into tether's own Ctrl+C shutdown, so expect `stopped pid N (clean shutdown)`. If 10 s pass with no exit, it sends SIGKILL and says so.
- It copies `server.log` into `evidence/`, deletes `state/`, and warns if the real config changed.
- Run it after every failed attempt too.
- Afterwards, `ls .nstack/verify-tether/<RUN>/evidence/` must still list the proof.
- `.nstack/verify-tether/node/` is a shared tool install. Leave it in place.

## Feature map

Read `features/README.md`, then the matching feature file. When a journey can't be driven, report it as a failure or as unverified with the reason. Never weaken the journey to make it pass.
