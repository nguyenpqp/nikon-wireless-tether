# Likes

Viewers can heart a photo, either in single view or by clicking the heart on a thumbnail with the mouse. They can then filter to show only liked photos. Likes belong to each viewer, kept in their browser and keyed by the folder (admin page) or the album (album page). Nobody else sees them.

> Status: written from `index.html`, the JS and `docs/` on 2026-12-14, **not yet driven**. The first run that drives it confirms or corrects each handle here, then deletes this line.

## Sub-features

- `like-single`: `Thích` (`#like`) toggles `aria-pressed`, and the tile gets `.liked`.
- `like-tile`: clicking `.thumb-heart` on a tile with the mouse likes the photo without opening it.
- `like-filter`: `Chỉ xem ảnh đã thích` (`#liked-only`) appears once something is liked. It filters the tiles, and `#count` reads `<n> ảnh đã thích`. `#no-likes` shows when the filter is on and nothing is liked.
- `like-persist`: likes survive a reload, and a new drive in the same run.
- `like-separate`: the admin page and an album page of the same folder keep separate lists.

## How to get to it (user POV)

- In single view, click the heart in the top bar.
- In the grid, hover a tile and click its heart.
- Click the heart button next to the count to filter.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch. The run's browser profile has no likes. That holds for a fresh run, because the profile lives in `state/browser-profile` and is deleted by `T stop`.

Steps:

- **Like in single view.** Open `SEED_0003.JPG`. Click `getByRole("button", { name: "Thích" })`. It reports `aria-pressed="true"`. Press `Escape`. `button.thumb[title="SEED_0003.JPG"]` has class `liked`.
- **Like from a tile.** Hover `button.thumb[title="SEED_0001.JPG"]`, then click its `.thumb-heart`. The tile gets `.liked`, and `#filename` did not change, because no photo opened.
- **Filter.** Click `Chỉ xem ảnh đã thích`. Exactly 2 tiles remain, and `#count` reads `2 ảnh đã thích`.
- **Persist.** Run `page.reload()`. Both tiles are still `.liked`. Read `localStorage` with `page.evaluate`. A key contains the folder `id` from `/api/folder`.
- **Separate.** Open an album link of the same folder (see album-sharing). Its tiles have no `.liked`.

## Gotchas

- Likes have no server-side effect. The side-effect proof is `localStorage` plus survival across a reload. Don't look for them in `config.json`.
- A tile heart responds only to a mouse click. A touch tap on a tile opens the photo instead.
- Two drives in the same run share likes. Run `like-filter` assertions from a known state, or count relative to the state at the start.
