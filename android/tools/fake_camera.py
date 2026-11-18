"""Plays the Z5II's FTP client against the phone app: login, PASV, and four uploads.

Uploads DSC_<stem>.JPG twice (the second must land as DSC_<stem>-1.JPG), a truncated
DSC_<stem>_cut.JPG (data connection closed halfway), DSC_<stem>.NEF and a .JPG that is
not a JPEG. Only the first two may reach the Gallery.

Run with the repo's venv, which has Pillow:
    .venv/bin/python android/tools/fake_camera.py --password 12345678 --stem 0001
"""
from __future__ import annotations

import argparse
import ftplib
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.test_e2e import make_jpeg  # noqa: E402


def log(line: str) -> None:
    print(line, flush=True)


def store(ftp: ftplib.FTP, name: str, data: bytes) -> str:
    try:
        reply = ftp.storbinary(f"STOR {name}", io.BytesIO(data))
    except ftplib.Error as e:
        reply = str(e)
    log(f"STOR {name} ({len(data)} bytes) -> {reply}")
    return reply


def store_truncated(ftp: ftplib.FTP, name: str, data: bytes) -> str:
    conn = ftp.transfercmd(f"STOR {name}")
    conn.sendall(data[: len(data) // 2])
    conn.close()
    try:
        reply = ftp.voidresp()
    except ftplib.Error as e:
        reply = str(e)
    log(f"STOR {name} (closed after {len(data) // 2} of {len(data)} bytes) -> {reply}")
    return reply


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=2121)
    parser.add_argument("--user", default="nikon")
    parser.add_argument("--password", required=True)
    parser.add_argument("--stem", required=True, help="DSC_<stem>.JPG; use a new one per run")
    args = parser.parse_args()

    ftp = ftplib.FTP()
    log(f"connect -> {ftp.connect(args.host, args.port, timeout=30)}")
    log(f"ftplib trusts the PASV host: {ftp.trust_server_pasv_ipv4_address}")
    log(f"login -> {ftp.login(args.user, args.password)}")
    for command in ("SYST", "FEAT", "PWD", "CWD /", "TYPE I", "NOOP"):
        log(f"{command} -> {ftp.sendcmd(command)!r}")
    log(f"PASV -> {ftp.sendcmd('PASV')}")

    full = make_jpeg(seed=1, size=(6048, 4032))
    name = f"DSC_{args.stem}.JPG"
    results = [
        store(ftp, name, full).startswith("226"),
        store(ftp, name, make_jpeg(seed=2)).startswith("226"),
        not store_truncated(ftp, f"DSC_{args.stem}_cut.JPG", full).startswith("226"),
        not store(ftp, f"DSC_{args.stem}.NEF", b"\x4d\x4d\x00\x2a" + bytes(4096)).startswith("226"),
        not store(ftp, f"DSC_{args.stem}_fake.JPG", b"not a jpeg\n" * 100).startswith("226"),
    ]
    log(f"SIZE {name} -> {ftp.sendcmd(f'SIZE {name}')}")
    log(f"NLST -> {ftp.nlst()}")
    log(f"QUIT -> {ftp.quit()}")
    if not all(results):
        log(f"FAIL: unexpected replies {results}")
        return 1
    log("OK: replies as expected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
