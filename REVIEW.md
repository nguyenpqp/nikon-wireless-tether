# Review instructions

This program runs on one person's computer, holds their original photos, and has an album port that can be open to the internet. Review for those risks first.

## Important

Report these as Important when the change causes them:

- **Access.** An album visitor or another device on the network reaches an admin route, the photo folder's path, the camera's state, the FTP password, or a photo outside the album, including through a symlink or `..`. A POST route runs without the `_sent_by_this_viewer` check. An album code appears in a log.
- **Photos.** A photo is overwritten, deleted, or moved against the user's intent, or a complete upload never reaches the list.
- **Growth.** A file store, cache, queue, dict, or thread count has no limit, or a limit can be passed without being brought back.
- **Blocking.** Slow work runs on the `ftp` thread or while `PhotoLibrary._lock` is held. A client that stops reading or sending holds a server thread with no deadline.
- **Races.** Shared state changes outside its lock, or an index from an old `epoch` is used on a new list. `docs/architecture.md` says which lock guards what.
- **Config.** Code writes the config file without `ConfigFile.update`, or a failed save is reported as saved.
- **Funnel.** Funnel can point at a port where the album server is not answering, or the program changes a Funnel entry it did not make.
- **Unsafe tests.** A test can reach the real `~/.nikon-tether.json`, `cache/`, `tailscale` CLI, or folder dialog.
- **Platforms.** Code works on macOS but fails on Windows, or needs a Python newer than 3.10.
- **Wrong docs.** The change makes a statement in `docs/` or `README.md` false, or claims a test on hardware that nobody did.

## Nit

Style, naming, and refactoring suggestions are Nit at most. Report at most five, and give the number of the rest.

These are worth a Nit:

- a guard for a state that cannot happen, or compatibility code for an old version that nobody runs
- a comment that repeats the code
- a test that checks internals, or that still passes when the behavior breaks

## Evidence

- Cite `file:line` for every finding, and give the input or order of events that makes it fail.
- Before you report a missing guard, look for it in the caller, in `app/server/access.py`, and in `docs/architecture.md`. Many limits and tradeoffs there are deliberate.
- For a race, name both threads and the order of their steps.
- A viewer change that claims to be smooth needs frame timing measured on 24 MP photos. Report it when the measurement is missing.

## Skip

- `app/static/qrcode.js`, which is third-party code
- line length
- a missing Android app, which was dropped (Android browsers still open album links)
- other remote access methods, since the user chose Tailscale Funnel
