"""Verification scaffolding: runs the real tether.main with every machine-wide side effect pointed into one run's state dir.

Started only by tv.py launch. Never run it against the user's own config.

    serve.py <state-dir> <evidence-dir> -- <tether.py flags>

What it replaces, and nothing else:
- tether.CONFIG_PATH  -> <state>/config.json        (the real ~/.nikon-tether.json is never read or written)
- tether.CACHE_DIR    -> <state>/cache              (the repo's cache/ belongs to the user's instance)
- tether.Tailscale    -> tests/fake_tailscale.py    (the real CLI would re-point the user's live Funnel)
- folder_dialog.choose_folder -> answers from <state>/dialog-answer (written by `tv.py pick-folder`), else "cancel"
- folder_dialog.open_folder   -> appends the folder to <evidence>/opened.log instead of opening Finder
"""
from __future__ import annotations

import signal
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO))

import tether  # noqa: E402
from app.share.tailscale import Tailscale  # noqa: E402
from app.system import folder_dialog  # noqa: E402

FAKE_TAILSCALE = REPO / "tests" / "fake_tailscale.py"


def main() -> int:
    state, evidence = Path(sys.argv[1]), Path(sys.argv[2])
    assert sys.argv[3] == "--"
    flags = sys.argv[4:]

    tether.CONFIG_PATH = state / "config.json"
    tether.CACHE_DIR = state / "cache"
    tailscale_state = state / "tailscale.json"
    tether.Tailscale = lambda: Tailscale(find=lambda: [sys.executable, str(FAKE_TAILSCALE), str(tailscale_state)])

    answer = state / "dialog-answer"
    dialog_log = evidence / "dialog.log"

    def choose_folder(initial: Path) -> Path | None:
        picked = None
        if answer.exists():
            picked = Path(answer.read_text().strip())
            answer.unlink()
        with dialog_log.open("a") as f:
            f.write(f"{time.strftime('%H:%M:%S')} dialog opened at {initial} -> {picked or 'cancel'}\n")
        return picked

    def open_folder(directory: Path) -> None:
        with (evidence / "opened.log").open("a") as f:
            f.write(f"{time.strftime('%H:%M:%S')} open {directory}\n")

    folder_dialog.choose_folder = choose_folder
    folder_dialog.open_folder = open_folder

    # A child of a non-interactive shell can inherit SIGINT as ignored; tv.py stop sends SIGTERM and expects tether's own shutdown.
    def interrupt(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, interrupt)
    signal.signal(signal.SIGTERM, interrupt)
    print(f"VERIFY: config={tether.CONFIG_PATH} cache={tether.CACHE_DIR} tailscale=fake:{tailscale_state}", flush=True)
    return tether.main(flags)


if __name__ == "__main__":
    sys.exit(main())
