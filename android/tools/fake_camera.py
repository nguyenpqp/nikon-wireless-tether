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
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.test_e2e import make_jpeg  # noqa: E402


def log(line: str) -> None:
    print(line, flush=True)


def pasv_address(ftp: ftplib.FTP) -> tuple[str, int]:
    reply = ftp.sendcmd("PASV")
    log(f"PASV -> {reply}")
    numbers = [int(n) for n in re.search(r"\((\d+(?:,\d+){5})\)", reply).group(1).split(",")]
    return ".".join(map(str, numbers[:4])), numbers[4] * 256 + numbers[5]


def store(ftp: ftplib.FTP, name: str, data: bytes) -> str:
    try:
        reply = ftp.storbinary(f"STOR {name}", _Reader(data))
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


class _Reader:
    def __init__(self, data: bytes):
        self.data, self.pos = data, 0

    def read(self, size: int = -1) -> bytes:
        end = len(self.data) if size < 0 else self.pos + size
        chunk, self.pos = self.data[self.pos:end], min(end, len(self.data))
        return chunk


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
    pasv_address(ftp)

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
