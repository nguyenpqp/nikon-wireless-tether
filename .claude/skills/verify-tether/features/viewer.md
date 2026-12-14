# Viewer

The viewer shows the folder as a grid of 120 px tiles, or one photo at a time with a thumbnail strip. Users move between photos by swipe, arrow keys or click. They zoom with double-click, pinch or keys, read the shooting info, and download the original. Gesture and transition choices follow Google Photos unless the user specified otherwise.

> Status: written from `index.html`, the JS and `docs/` on 2026-12-14, **not yet driven**. The first run that drives it confirms or corrects each handle here, then deletes this line.

## Sub-features

- `view-modes`: the buttons `Xem từng ảnh` and `Lưới ảnh`, and the key `g`, switch between single view and the grid.
- `view-open`: clicking a tile opens that photo, and `#filename` shows its name.
- `view-step`: ArrowLeft and ArrowRight step through photos (swipe on touch). `#hint-prev`/`#hint-next` are motion hints shown while moving, not buttons. `End` jumps to the newest.
- `view-zoom`: double-click, `+` and `-`, `0` (fit) and `1` (1:1) change the zoom.
- `view-info`: `Thông tin ảnh` or the key `i` shows exposure details: `1/250`, `f/2.8`, `ISO 400`, `50mm`, `NIKON Z5_2` and the lens.
- `view-download`: `Tải ảnh về` downloads the original byte-for-byte, and the tile gets the `.got` class.
- `view-close`: `Đóng, về lưới ảnh` or `Escape` returns to the grid.

## How to get to it (user POV)

- Open `http://localhost:<port>/` on the PC, or an album link on a phone or another computer.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch, with 3 seeds.

Steps:

- **Open a photo.** Click `Lưới ảnh`, then click `button.thumb[title="SEED_0002.JPG"]`. `#filename` reads `SEED_0002.JPG`, and `button "Xem từng ảnh"` is `[pressed]` in the ARIA snapshot.
- **Step.** Press `ArrowLeft`. `#filename` reads `SEED_0001.JPG`. Press `End`. It reads `SEED_0003.JPG`.
- **Info.** Press `i`, or click `Thông tin ảnh`. `#details` is visible, and `#exposure` contains `1/250` and `f/2.8`. Cross-check against `GET /api/photos/SEED_0003.JPG`, field `exif`.
- **Download.** Wrap the click on `Tải ảnh về` in `page.waitForEvent("download")`, then `download.saveAs(ctx.out + "/downloads/x.jpg")`. Compare its sha256 with `state/photos/<name>`.
- **Zoom.** Press `1`, take a screenshot, press `0`, take a screenshot. Prove the change with the transform of `#photo` (`getComputedStyle(...).transform`).
- **Close.** Press `Escape`. The grid is visible again, and `#grid button.thumb.sel` is the photo you had open.

## Gotchas

- The viewport is 1280×800 desktop. Phone layouts (`cramped()`, where the `g` key is disabled) need `page.setViewportSize({ width: 390, height: 844 })` and touch emulation, and Firefox has no touch emulation. Record swipe and pinch as unverified.
- Smoothness claims need frame timing on real 24 MP photos (`T upload --file`). The fixtures are too small to show jank.
- Flipping to a photo whose original is already cached must show it directly, with no thumbnail dissolve. Check this by watching the rendered `#photo` source, not by a screenshot alone.
