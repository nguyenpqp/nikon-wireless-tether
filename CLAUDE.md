# Nikon Tether

One Python process (`tether.py`) receives JPEGs from a Nikon Z camera over FTP and shows them in the browser at once. It serves three things:

- the FTP server, default port 2121
- the viewer and admin page, default port 8080, for this computer only
- the album links for family, default port 8090, which Tailscale Funnel can expose to the internet

There is no database, no build step, and no frontend framework. It runs on macOS and Windows. The Android app was dropped, so do not add code for it. Family members still open album links in phone browsers, Android included.

`docs/architecture.md` explains the modules, threads, locks, limits, and data flow. Find the section for the part you are changing with `grep -n '^##' docs/architecture.md`, and read it first. `docs/api.md` describes the HTTP routes.

## Never touch the user's running instance

The user runs this program for real on this machine, with a public Funnel link.

- Do not run `tether.py`, `run.command`, or `run.bat` directly. They use the real `~/.nikon-tether.json` and `cache/`, and they can change where the real Funnel points.
- To see a change in the real app, use the `verify-tether` skill. It launches an isolated copy on free ports.
- Do not open or drive `localhost:8080` or `localhost:8090`, and do not stop a process you did not start.
- Do not run `tests.system.unsafe_folder_dialog`. It opens a real folder dialog on macOS.

## Tests

Run these from the repo root:

```
.venv/bin/python -m unittest discover -s tests -t .          # everything, about 4 minutes
.venv/bin/python -m unittest discover -s tests/share -t .    # one folder
.venv/bin/python -m unittest tests.server.test_page          # one file
```

Tracebacks in the output are normal, since tests cause errors on purpose. Read the last line.

A new git worktree has no `.venv`, and both the tests and `verify-tether` need one. Link the one in the main checkout:

```
[ -e .venv ] || ln -s "$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.venv" .venv
```

`.gitignore` does not cover the link. Do not commit it, and delete it before you remove the worktree.

- Build tests on `tests/support.py` and the `case.py` of their folder. They supply temporary folders, free ports, and the fake Tailscale.
- A test must never reach the real config file, `cache/`, the `tailscale` CLI, or a folder dialog.
- There are no JavaScript unit tests. Check a change under `app/static/` with `verify-tether`.

## Rules when changing code

**Page files.** `app/server/page.py` joins the CSS and JavaScript once at start, so restart the program to see an edit. A new file must be listed in `STYLES` or `SCRIPTS`, or the program does not start. All scripts share one scope and run in the `SCRIPTS` order.

**Admin code stays out of albums.** Album pages carry no file from `app/static/admin/`. Code in `viewer/` may use an admin name only where `AdminSeamTests.ALLOWED` in `tests/server/test_page.py` lists it. Code in `viewer/` uses relative URLs such as `api/photos`, because the same page is also served under `/a/<code>/`.

**Routes.** Every route in `app/server/handler.py` names its roles, `ADMIN` or `EVERYONE`. Give a route `EVERYONE` only when a stranger with an album link may call it. Update `docs/api.md` in the same change.

**Everything is bounded.** Every store on disk and every collection that grows in memory needs a fixed limit and a rule for what to drop. Prefer a constant to a new setting. **Xóa ảnh thu nhỏ và xem trước** on the admin page must also clear any new cache on disk. Add the limit to `docs/architecture.md` and test it.

**Config.** Only `ConfigFile.update` writes the config file. Use `save_or_warn` when the program should go on after a failed save.

**User's photos.** Never overwrite, move, or delete a photo that the user put in a folder. The program deletes only uploads that arrived incomplete.

**FTP thread.** All FTP callbacks run on one thread. Slow work there stalls every upload.

**Viewer motion.** Where the user has not chosen a behavior, copy Google Photos. Before merging a change to opening, flipping, or zooming, measure frame timing in Firefox on real 24 MP photos and compare it with the old version. Small generated JPEGs hide dropped frames.

## Language and docs

- Text that the user sees is Vietnamese: the page, terminal messages, `README.md`, and `docs/`. Code, comments, log messages, and commit messages are English.
- Update `docs/` in the same change as the behavior it describes.
- `README.md` lists features only, with no test status.
- Do not write that a device or system was tested unless it was. The end of `docs/architecture.md` lists what has been tried on real hardware.

## Commits

Write the subject as a plain English sentence that says what changes, such as `Keep a failed config write out of the next one`, with no `feat:` or `fix:` prefix. Put the reason in the body.
