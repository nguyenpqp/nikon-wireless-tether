"""End-to-end check on a running emulator with the app installed and its server started.

Routes 2121 and the passive ports into the emulator, runs fake_camera.py with a fresh stem,
then asserts from MediaStore that exactly DSC_<stem>.JPG and DSC_<stem>-1.JPG landed in
Pictures/NikonTether with the bytes the camera sent, and that no temp file was left behind.

    .venv/bin/python android/tools/emulator_check.py --serial emulator-5580
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.test_e2e import make_jpeg  # noqa: E402

ADB = os.path.expanduser("~/Library/Android/sdk/platform-tools/adb")
PACKAGE = "app.nikontether"


def adb(serial: str, *args: str) -> bytes:
    return subprocess.run([ADB, "-s", serial, *args], check=True, capture_output=True).stdout


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial", required=True)
    args = parser.parse_args()
    serial = args.serial

    # Through the emulator's own NAT, so connections arrive on its network interface
    # rather than loopback, as a camera's would on Wi-Fi. Fails harmlessly for a port already redirected.
    for port in [2121, *range(60000, 60101)]:
        subprocess.run([ADB, "-s", serial, "emu", "redir", "add", f"tcp:{port}:{port}"], capture_output=True)

    prefs = adb(serial, "shell", "run-as", PACKAGE, "cat", "shared_prefs/settings.xml").decode()
    password = re.search(r'name="password">(\d{8})<', prefs).group(1)
    stem = time.strftime("%H%M%S")
    camera = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("fake_camera.py")), "--password", password, "--stem", stem],
        capture_output=True, text=True,
    )
    print(camera.stdout, end="")
    failures = [] if camera.returncode == 0 else ["fake_camera.py failed"]

    rows = adb(
        serial, "shell", "content", "query", "--uri", "content://media/external/images/media",
        "--projection", "_display_name:relative_path",
    ).decode()
    mine = [line for line in rows.splitlines() if f"DSC_{stem}" in line]
    print("\n".join(mine))
    found = {re.search(r"_display_name=([^,]+),", line).group(1): line for line in mine}
    expected = {f"DSC_{stem}.JPG": make_jpeg(seed=1, size=(6048, 4032)), f"DSC_{stem}-1.JPG": make_jpeg(seed=2)}
    if set(found) != set(expected):
        failures.append(f"album holds {sorted(found)}, expected {sorted(expected)}")
    for name, data in expected.items():
        line = found.get(name, "")
        if "relative_path=Pictures/NikonTether/" not in line:
            failures.append(f"{name} not in Pictures/NikonTether: {line!r}")
            continue
        # `adb shell content read` fails on API 29 with a SecurityException, so read the file itself.
        stored = adb(serial, "exec-out", "cat", f"/sdcard/Pictures/NikonTether/{name}")
        if stored != data:
            failures.append(f"{name}: stored {len(stored)} bytes differ from the {len(data)} sent")

    leftovers = adb(serial, "shell", "run-as", PACKAGE, "ls", "no_backup/incoming").decode().split()
    if leftovers:
        failures.append(f"temp files left: {leftovers}")

    for failure in failures:
        print(f"FAIL: {failure}")
    if not failures:
        print(f"OK: exactly {sorted(expected)} saved with the camera's bytes, temp folder empty")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
