# Viewer

The viewer shows the folder as a grid of 120 px tiles, or one photo at a time with a thumbnail strip. Users move between photos by swipe, arrow keys or click. They zoom with double-click, pinch or keys, read the shooting info, and download the original. Gesture and transition choices follow Google Photos unless the user specified otherwise.

## Sub-features

- `view-modes`: the buttons `Xem từng ảnh` and `Lưới ảnh`, and the key `g`, switch between single view and the grid.
- `view-open`: clicking a tile opens that photo, and `#filename` shows its name.
- `view-step`: ArrowLeft goes to the newer photo and ArrowRight to the older one (swipe on touch). With a mouse, `#hint-prev`/`#hint-next` show on hover and can be clicked. `End` jumps to the newest.
- `view-zoom`: double-click, `+` and `-`, `0` (fit) and `1` (1:1) change the zoom.
- `view-info`: `Thông tin ảnh` or the key `i` shows `1/250`, `f/2.8`, `ISO 400` and `50mm` in `#exposure`, and `NIKON Z5_2` and the lens in `#meta`.
- `view-download`: the link `Tải ảnh về` (`#download`) downloads the original byte-for-byte, and the tile gets the `.got` class. It is hidden on `localhost`, where the photo is already on disk, so use an album page.
- `view-close`: `Đóng, về lưới ảnh` or `Escape` closes a photo opened from the grid. `Escape` first closes the info panel or undoes the zoom. In single view it does not go to the grid.

## How to get to it (user POV)

- Open `http://localhost:<port>/` on the PC, or an album link on a phone or another computer.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch, with 3 seeds.

Steps:

- **Proven journey.** Run `T browse <RUN> viewer .claude/skills/verify-tether/drives/viewer.mjs`. It covers every sub-feature except the clickable hints:
  1. Switches to the grid with `g`, opens `SEED_0002.JPG`, and steps with the arrow keys and `End`. `Lưới ảnh` stays pressed, because the photo is opened over the grid.
  2. Opens and closes the info with `i`.
  3. Zooms with `1`, `0`, `+`, `-` and a double-click. The proof is `#note` reading `100%` and the transform of `#photo`.
  4. Closes with `Escape`, then once with the `Đóng, về lưới ảnh` button. The open photo's tile has `.sel`.
  5. Turns sharing on, opens the receive folder's album link, downloads, and compares the sha256.

## Gotchas

- The viewport is 1280×800 desktop. Phone layouts (`cramped()`, where the `g` key is disabled) need `page.setViewportSize({ width: 390, height: 844 })` and touch emulation, and Firefox has no touch emulation. Record swipe and pinch as unverified.
- Smoothness claims need frame timing on real 24 MP photos (`T upload --file`). The fixtures are too small to show jank.
- Opening a photo from the grid shows a cached original directly. Flipping shows the preview first and then dissolves to the original, and never shows the thumbnail. Check this by watching the rendered `#photo` source, not by a screenshot alone.
- Scope tiles to `#grid`. A hidden `#strip` can hold a tile with the same `title`.
- Zoom animates for about 220 ms, so poll the transform.
- The view mode and the info panel are remembered in `localStorage`, so they carry over between drives of one run.
