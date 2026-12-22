# Likes

Viewers can heart a photo, either in single view or by clicking the heart on a thumbnail with the mouse. They can then filter to show only liked photos. Likes belong to each viewer, kept in their browser and keyed by the folder (admin page) or the album (album page). Nobody else sees them.

## Sub-features

- `like-single`: `#like` toggles `aria-pressed`, and its name changes from `Thích` to `Bỏ thích`. The tile gets `.liked`.
- `like-tile`: clicking `.thumb-heart` on a tile with the mouse likes the photo without opening it.
- `like-filter`: `Chỉ xem ảnh đã thích` (`#liked-only`) appears once something is liked, and stays while the filter is on. It filters the tiles, and `#count` reads `<n> ảnh đã thích`. `#no-likes` shows when the filter is on and nothing is liked.
- `like-deleted`: a photo deleted from the folder loses its like.
- `like-persist`: likes survive a reload, and a new drive in the same run.
- `like-separate`: the admin page and an album page of the same folder keep separate lists.

## How to get to it (user POV)

- In single view, click the heart in the top bar.
- In the grid, hover a tile and click its heart.
- Click the heart button next to the count to filter.

## Driving it with tv + Playwright Firefox

Preconditions:

- Baseline launch with 3 seeds. The run's browser profile has no likes. That holds for a fresh run, because the profile lives in `state/browser-profile` and is deleted by `T stop`.

Steps:

- **Proven journey.** Run `T browse <RUN> likes .claude/skills/verify-tether/drives/likes.mjs`. It covers every sub-feature:
  1. Likes `SEED_0003.JPG` in the photo view and `SEED_0001.JPG` on its tile.
  2. Filters to `2 ảnh đã thích`, reloads, and reads `localStorage`.
  3. Likes a photo on the folder's album page, and checks that both pages keep their own list.
  4. Deletes a liked photo, unlikes the last one, sees `#no-likes`, and turns the filter off.

## Gotchas

- Use `#like`, not `getByRole("button", { name: "Thích" })`. That name also matches `Bỏ thích` and `Chỉ xem ảnh đã thích`.
- The key is `likes:<id>`, a JSON list of file names, and `likes:<id>:only` holds the filter. `<id>` is `id` from the page's own `api/folder`. The admin and album pages are also different origins, so an album page without hearts does not prove the keys differ. Compare the ids.
- Likes have no server-side effect. The side-effect proof is `localStorage` plus survival across a reload. Don't look for them in `config.json`.
- A tile heart responds only to a mouse click. A touch tap on a tile opens the photo instead.
- Two drives in the same run share likes and the filter. Use a fresh run for the likes drive.
