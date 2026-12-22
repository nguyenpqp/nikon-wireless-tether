# Nikon Tether verification map

This directory is the maintained source for verifying what users of Nikon Tether see. Read this index before driving, then use the matching feature file as the recipe. `T` below means `.claude/skills/verify-tether/scripts/tv`, run from the repo root.

## Baseline preconditions

- Start the instance with `T launch` only. Never start it with `python tether.py` or `run.command`, and never drive `localhost:8080`. The user's own instance and live Funnel live there.
- `T doctor <RUN>` prints `DOCTOR OK`.
- The receive folder `state/photos` holds `SEED_0001.JPG`..`SEED_0003.JPG`, which are older than launch time.
- FTP is on with user `verify` and the per-run password in `run.json`. The camera state is `none` until the first upload.
- Sharing is off. The fake Tailscale reports `Running` on `verify.tail0000.ts.net`.
- The browser profile is fresh for the run, so there are no likes yet. It lives until `T stop`.

## Driving conventions

- Prefer roles and Vietnamese accessible names (`getByRole("button", { name: "Lưới ảnh" })`), then ids from `index.html`, and never coordinates.
- Each drive runs with `T browse <RUN> <feature-id> <drive.mjs>`. The script is copied to `evidence/<feature-id>/drive.mjs`.
- Use `T upload` for the camera side, plain shell (`cp`, `rm`, `mv` in `state/photos`) for "the user edits the folder by hand", and `T pick-folder` before any click that opens a folder dialog.
- `T api` is for setup and for reading side effects only.

## Proof and skip reporting

- Capture the user action and the resulting state: the before screenshot, the after screenshot, and an ARIA snapshot of the end state.
- Pair what is on screen with a side effect: a file on disk, `/api/photos`, `state/config.json`, `evidence/dialog.log`/`opened.log`, or `server.log`.
- Record the feature id and entry point with every artifact. The `steps.log` STEP lines do this.
- Report a path that can't be driven as unverified, giving the command you tried and the unmet precondition. Don't claim it through another entry point.
- The native folder dialog, Finder, the real Tailscale Funnel, and non-Firefox browsers are always unverified here.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. Then come exactly four H2s, in this order: `Sub-features`, `How to get to it (user POV)`, `Driving it with tv + Playwright Firefox` (which starts with `Preconditions:`), and `Gotchas`.

## Features

Each feature has a proven drive in `../drives/<feature-id>.mjs`. All six passed on 2026-12-22, each on its own fresh `T launch`. They change photos, likes, albums and settings, so give each drive a fresh run. Runs can go side by side.

- [Camera upload](./camera-upload.md): a photo sent over FTP appears live in every open viewer; covers camera status.
- [Folder sync](./folder-sync.md): photos copied into or deleted from the folder by hand appear or disappear; a missing folder and its Thử lại.
- [Viewer](./viewer.md): grid and single photo, moving between photos, zoom, info, download.
- [Likes](./likes.md): heart on a photo or a tile, and the liked-only filter, per viewer.
- [Album sharing](./album-sharing.md): turning sharing on, adding an album, the family link, and album on/off, rename, change link, remove.
- [Admin settings](./admin-settings.md): Cài máy ảnh (FTP settings, changing the folder), Cài đặt khác (cache caps, clearing the cache).
