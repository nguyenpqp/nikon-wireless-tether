#!/usr/bin/env python3
"""Drive one isolated Nikon Tether instance for verification. See ../SKILL.md for the full recipe.

    tv.py launch [--no-ftp] [--seed N]       start an instance, print its run id and URLs
    tv.py doctor  RUN                         read-only: is this instance ours, up, and isolated?
    tv.py upload  RUN [--count N] [--file JPG ...] [--name NAME]   send photos over FTP like the camera
    tv.py api     RUN METHOD PATH [JSON]      call the viewer port as the admin page does (Origin + JSON set)
    tv.py pick-folder RUN PATH                the next folder dialog answers PATH (no file: it answers cancel)
    tv.py browse  RUN FEATURE DRIVE.mjs [--headed]   run a Playwright Firefox drive; evidence/<FEATURE>/
    tv.py stop    RUN                         stop what launch started, delete scratch state, keep evidence

Every run lives in <repo>/.nstack/verify-tether/<run>/: state/ is scratch (deleted by stop), evidence/ survives.
"""
from __future__ import annotations

import argparse
import ftplib
import hashlib
import http.client
import json
import os
import random
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import NoReturn

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
RUNS = REPO / ".nstack" / "verify-tether"
PYTHON = REPO / ".venv" / "bin" / "python"
NODE_DIR = RUNS / "node"
PLAYWRIGHT = "playwright@1.65.1"  # the version whose Firefox build (1572) is in ~/Library/Caches/ms-playwright
REAL_CONFIG = Path.home() / ".nikon-tether.json"
USER = "verify"
READY_LINES = ("Đã có ", "Không thấy thư mục ảnh")


def die(msg: str) -> NoReturn:
    print(f"FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def free_ports(count: int) -> list[int]:
    socks = [socket.socket() for _ in range(count)]
    try:
        for s in socks:
            s.bind(("0.0.0.0", 0))
        return [s.getsockname()[1] for s in socks]
    finally:
        for s in socks:
            s.close()


def free_block(size: int = 11) -> list[int]:
    for _ in range(200):
        low = random.randrange(50000, 64000)
        socks = []
        try:
            for p in range(low, low + size):
                s = socket.socket()
                socks.append(s)
                s.bind(("0.0.0.0", p))
            return [low, low + size - 1]
        except OSError:
            continue
        finally:
            for s in socks:
                s.close()
    die("no free passive port block")


def load(run: str) -> tuple[Path, dict]:
    d = RUNS / run
    info = d / "run.json"
    if not info.exists():
        die(f"no run {run} under {RUNS}")
    return d, json.loads(info.read_text())


def http_req(port: int, method: str, path: str, body: bytes | None = None, admin_write: bool = False):
    headers = {"Host": f"localhost:{port}"}
    if admin_write:
        headers |= {"Origin": f"http://localhost:{port}", "Content-Type": "application/json"}
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, body=body, headers=headers)
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def cmdline(pid: int) -> str:
    return subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout.strip()


def listening_ports(pid: int) -> set[int]:
    out = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN"], capture_output=True, text=True).stdout
    return {int(line.split()[-2].rsplit(":", 1)[1]) for line in out.splitlines()[1:]}


def cmd_launch(a) -> None:
    if not PYTHON.exists():
        die(f"{PYTHON} missing: link or build .venv as SKILL.md's prerequisites say, then retry")
    run = time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}"
    d = RUNS / run
    state, evidence = d / "state", d / "evidence"
    photos = state / "photos"
    photos.mkdir(parents=True)
    evidence.mkdir()
    sys.path.insert(0, str(REPO))
    from tests.support import make_jpeg  # the repo's own fixture: a Z5II-like JPEG with EXIF

    for i in range(a.seed):
        (photos / f"SEED_{i + 1:04d}.JPG").write_bytes(make_jpeg(seed=i))
        old = time.time() - 600 + i
        os.utime(photos / f"SEED_{i + 1:04d}.JPG", (old, old))
    (state / "tailscale.json").write_text(json.dumps({"status": {
        "BackendState": "Running",
        "Self": {"DNSName": "verify.tail0000.ts.net.",
                 "CapMap": {"https": None, "funnel": None, "https://tailscale.com/cap/funnel-ports?ports=443": None}}}}))
    http_port, ftp_port, share_port = free_ports(3)
    password = f"v{random.randrange(10**8):08d}"  # per run: the FTP port binds 0.0.0.0 while the run is up
    passive = free_block()
    flags = ["--dir", str(photos), "--no-dialog", "--http-port", str(http_port), "--share-port", str(share_port)]
    if a.no_ftp:
        flags.append("--no-ftp")
    else:
        flags += ["--ftp-port", str(ftp_port), "--passive-ports", f"{passive[0]}-{passive[1]}", "--user", USER, "--password", password]
    log = d / "server.log"
    env = {**os.environ, "HOME": str(state / "home")}
    (state / "home").mkdir()
    proc = subprocess.Popen([str(PYTHON), str(HERE / "serve.py"), str(state), str(evidence), "--", *flags],
                            cwd=REPO, stdout=log.open("w"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            env=env, start_new_session=True)
    info = {"run": run, "pid": proc.pid, "http_port": http_port, "share_port": share_port,
            "ftp_port": None if a.no_ftp else ftp_port, "passive": None if a.no_ftp else passive,
            "user": USER, "password": password, "photos": str(photos), "state": str(state), "evidence": str(evidence),
            "viewer": f"http://localhost:{http_port}/", "real_config_sha": sha(REAL_CONFIG)}
    (d / "run.json").write_text(json.dumps(info, indent=2))
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            die(f"instance exited with {proc.returncode} before ready; see {log}")
        text = log.read_text(errors="replace")
        if any(line in text for line in READY_LINES):
            status, body = http_req(http_port, "GET", "/api/folder")
            if status == 200 and json.loads(body).get("local") is True:
                print(json.dumps(info, indent=2))
                print(f"READY run={run}")
                return
        time.sleep(0.2)
    die(f"not ready in 60s; see {log}. Run: tv.py stop {run}")


def cmd_doctor(a) -> None:
    d, info = load(a.run)
    problems = []
    pid = info["pid"]
    if not pid_alive(pid):
        die(f"pid {pid} is not running (stale run; tv.py stop {a.run} to clean up)")
    if "serve.py" not in cmdline(pid) or info["state"] not in cmdline(pid):
        die(f"pid {pid} is not this run's serve.py: {cmdline(pid)!r}. Do not drive it.")
    ports = listening_ports(pid)
    want = {info["http_port"]} | ({info["ftp_port"]} if info["ftp_port"] else set())
    if not want <= ports:
        problems.append(f"pid {pid} listens on {sorted(ports)}, expected at least {sorted(want)}")
    status, body = http_req(info["http_port"], "GET", "/api/folder")
    folder = json.loads(body) if status == 200 else {}
    if status != 200 or folder.get("path") != info["photos"] or not folder.get("local"):
        problems.append(f"/api/folder -> {status} {body[:200]!r}; expected local=true path={info['photos']}")
    status, body = http_req(info["http_port"], "GET", "/api/admin/status")
    camera = json.loads(body).get("camera", {}).get("state") if status == 200 else f"HTTP {status}"
    if "tailscale=fake:" not in (d / "server.log").read_text(errors="replace"):
        problems.append("server.log lacks the VERIFY tailscale=fake line: isolation not in force")
    if sha(REAL_CONFIG) != info["real_config_sha"]:
        problems.append(f"{REAL_CONFIG} changed since launch: isolation broke, stop and report")
    if info["ftp_port"]:
        try:
            with socket.create_connection(("127.0.0.1", info["ftp_port"]), timeout=5) as s:
                banner = s.recv(200).decode(errors="replace").strip()
            if not banner.startswith("220"):
                problems.append(f"FTP banner {banner!r}")
        except OSError as err:
            problems.append(f"FTP port {info['ftp_port']}: {err}")
    print(f"run={a.run} pid={pid} viewer={info['viewer']} camera={camera} photos={len(list(Path(info['photos']).glob('*'))) if Path(info['photos']).exists() else 'MISSING'}")
    if problems:
        for p in problems:
            print("PROBLEM:", p)
        sys.exit(1)
    print("DOCTOR OK")


def cmd_upload(a) -> None:
    _, info = load(a.run)
    if not info["ftp_port"]:
        die("this run was launched with --no-ftp")
    sys.path.insert(0, str(REPO))
    from tests.support import make_jpeg

    items: list[tuple[str, bytes]] = [(Path(f).name, Path(f).read_bytes()) for f in a.file]
    stamp = int(time.time()) % 10000
    for i in range(a.count if not a.file else 0):
        name = a.name if a.name and a.count == 1 else f"DSC_{stamp + i:04d}.JPG"
        items.append((name, make_jpeg(seed=stamp + i)))
    # The receive folder can move (Đổi thư mục), so ask the instance where uploads land now.
    status, body = http_req(info["http_port"], "GET", "/api/folder")
    folder = Path(json.loads(body)["path"]) if status == 200 else Path(info["photos"])
    ftp = ftplib.FTP()
    ftp.connect("127.0.0.1", info["ftp_port"], timeout=30)
    ftp.login(info["user"], info["password"])
    ftp.set_pasv(True)
    for name, data in items:
        import io
        reply = ftp.storbinary(f"STOR {name}", io.BytesIO(data))
        on_disk = folder / name
        print(f"STOR {name} {len(data)}B -> {reply!r}; on disk: {on_disk.stat().st_size if on_disk.exists() else 'MISSING'}B")
    ftp.quit()


def cmd_api(a) -> None:
    _, info = load(a.run)
    body = a.json.encode() if a.json is not None else (b"{}" if a.method == "POST" else None)
    status, data = http_req(info["http_port"], a.method, a.path, body, admin_write=a.method != "GET")
    print(status)
    print(data.decode(errors="replace"))


def cmd_pick_folder(a) -> None:
    _, info = load(a.run)
    target = Path(a.path).resolve()
    Path(info["state"], "dialog-answer").write_text(str(target))
    print(f"next folder dialog answers {target}")


def cmd_browse(a) -> None:
    d, _ = load(a.run)
    if not (NODE_DIR / "node_modules" / "playwright").exists():
        NODE_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(["npm", "install", "--prefix", str(NODE_DIR), "--prefer-offline", "--no-audit", "--no-fund", PLAYWRIGHT], check=True)
        subprocess.run([str(NODE_DIR / "node_modules" / ".bin" / "playwright"), "install", "firefox"], check=True)
    args = ["node", str(HERE / "browse.mjs"), str(d / "run.json"), a.feature, str(Path(a.drive).resolve())]
    sys.exit(subprocess.run(args + (["--headed"] if a.headed else [])).returncode)


def cmd_stop(a) -> None:
    d, info = load(a.run)
    pid = info["pid"]
    if pid_alive(pid) and "serve.py" in cmdline(pid) and info["state"] in cmdline(pid):
        os.kill(pid, signal.SIGTERM)
        for _ in range(100):
            if not pid_alive(pid):
                break
            time.sleep(0.1)
        else:
            print(f"pid {pid} ignored SIGTERM for 10s; sending SIGKILL")
            os.kill(pid, signal.SIGKILL)
        stopped_cleanly = "Đang dừng" in (d / "server.log").read_text(errors="replace")
        print(f"stopped pid {pid} ({'clean shutdown' if stopped_cleanly else 'NO shutdown line in server.log'})")
    elif pid_alive(pid):
        print(f"pid {pid} is alive but is not this run's serve.py; left it alone")
    else:
        print(f"pid {pid} already gone")
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        pass
    # Evidence and the server log stay; only the scratch photos, cache, config and fake tailscale state go.
    shutil.copy2(d / "server.log", Path(info["evidence"]) / "server.log")
    if Path(info["state"]).exists():
        subprocess.run(["chmod", "-R", "u+rwx", info["state"]], check=False)
        shutil.rmtree(info["state"])
    if sha(REAL_CONFIG) != info["real_config_sha"]:
        print(f"WARNING: {REAL_CONFIG} differs from launch time")
    print(f"evidence kept at {info['evidence']}")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("launch")
    s.add_argument("--no-ftp", action="store_true")
    s.add_argument("--seed", type=int, default=3, help="photos in the folder before launch (default 3)")
    for name in ("doctor", "stop"):
        sub.add_parser(name).add_argument("run")
    s = sub.add_parser("upload")
    s.add_argument("run")
    s.add_argument("--count", type=int, default=1)
    s.add_argument("--file", action="append", default=[], help="send this JPEG (repeatable) instead of generated ones")
    s.add_argument("--name", help="file name for a single generated photo")
    s = sub.add_parser("api")
    s.add_argument("run")
    s.add_argument("method", choices=["GET", "POST"])
    s.add_argument("path")
    s.add_argument("json", nargs="?")
    s = sub.add_parser("browse")
    s.add_argument("run")
    s.add_argument("feature")
    s.add_argument("drive")
    s.add_argument("--headed", action="store_true")
    s = sub.add_parser("pick-folder")
    s.add_argument("run")
    s.add_argument("path")
    a = p.parse_args()
    {"launch": cmd_launch, "doctor": cmd_doctor, "upload": cmd_upload, "api": cmd_api,
     "pick-folder": cmd_pick_folder, "browse": cmd_browse, "stop": cmd_stop}[a.cmd](a)


if __name__ == "__main__":
    main()
