from __future__ import annotations

import argparse
import functools
import json
import logging
import os
import secrets
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from nikon_tether.folder_dialog import choose_folder
from nikon_tether.library import FolderWatcher, PhotoLibrary, Prerenderer
from nikon_tether.web import ViewerServer

DEFAULT_DIR = Path.home() / "Pictures" / "NikonTether"
CONFIG_PATH = Path.home() / ".nikon-tether.json"
# Probe targets for the UDP-connect trick. No packet is sent; the OS only picks the
# outgoing interface, so a camera access point (no internet, no default route) is
# found through its own subnet.
_PROBE_TARGETS = ("8.8.8.8", "192.168.1.1", "192.168.0.1", "10.0.0.1", "172.16.0.1")


def load_config(config_path: Path) -> dict:
    if not config_path.exists():
        return {}
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except ValueError as err:
        sys.exit(f"Không đọc được {config_path}: {err}. Sửa hoặc xóa file đó.")
    if not isinstance(config, dict):
        sys.exit(f"{config_path} phải là một đối tượng JSON. Sửa hoặc xóa file đó.")
    return config


def save_config(config_path: Path, config: dict) -> None:
    fd = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)


def save_last_dir(config_path: Path, directory: Path) -> None:
    config = load_config(config_path)
    config["last_dir"] = str(directory)
    save_config(config_path, config)


def resolve_password(explicit: str | None, config_path: Path) -> str:
    if explicit is not None:
        return explicit
    config = load_config(config_path)
    password = config.get("password")
    if isinstance(password, str) and password:
        return password
    # Digits only: the camera's keypad makes anything else slow to type.
    password = f"{secrets.randbelow(10**8):08d}"
    config["password"] = password
    save_config(config_path, config)
    return password


def resolve_photo_dir(args: argparse.Namespace, config_path: Path) -> Path:
    if args.dir is not None:
        chosen = args.dir.expanduser().resolve()
        save_last_dir(config_path, chosen)
        return chosen
    saved = load_config(config_path).get("last_dir")
    initial = Path(saved) if isinstance(saved, str) and Path(saved).is_dir() else DEFAULT_DIR
    chosen = None if args.no_dialog else choose_folder(initial)
    if chosen is None:
        print(f"Dùng thư mục: {initial}")
        return initial.expanduser().resolve()
    chosen = chosen.expanduser().resolve()
    save_last_dir(config_path, chosen)
    return chosen


def parse_port_range(text: str) -> range:
    try:
        low, high = (int(part) for part in text.split("-"))
    except ValueError:
        raise argparse.ArgumentTypeError("expected LOW-HIGH, for example 60000-60100")
    if not 1024 <= low <= high <= 65535:
        raise argparse.ArgumentTypeError("ports must satisfy 1024 <= LOW <= HIGH <= 65535")
    return range(low, high + 1)


def local_ipv4_addresses() -> list[str]:
    found: list[str] = []

    def add(ip: str) -> None:
        if not ip.startswith(("127.", "169.254.", "0.")) and ip not in found:
            found.append(ip)

    for target in _PROBE_TARGETS:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.connect((target, 9))
                add(s.getsockname()[0])
            except OSError:
                continue
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except socket.gaierror:
        pass
    return found


def firewall_help(args: argparse.Namespace) -> list[str]:
    ports = [("Nikon Tether HTTP", str(args.http_port))]
    if not args.no_ftp:
        passive = args.passive_ports
        ports = [
            ("Nikon Tether FTP", str(args.ftp_port)),
            ("Nikon Tether FTP passive", f"{passive.start}-{passive[-1]}"),
        ] + ports
    if sys.platform == "win32":
        lines = ["Tường lửa Windows (chạy PowerShell hoặc CMD với quyền Administrator, một lần):"]
        lines += [
            f'  netsh advfirewall firewall add rule name="{name}" dir=in action=allow protocol=TCP localport={port}'
            for name, port in ports
        ]
        return lines
    if sys.platform == "darwin":
        return [
            "Tường lửa macOS: khi hộp thoại hỏi 'Allow incoming network connections' cho Python, chọn Allow.",
            "Nếu đã chọn Deny hoặc không thấy hộp thoại: System Settings > Network > Firewall,",
            "tắt Firewall hoặc thêm Python vào danh sách cho phép kết nối đến.",
        ]
    return ["Tường lửa: mở các cổng TCP " + ", ".join(port for _, port in ports) + "."]


def print_instructions(args: argparse.Namespace, addresses: list[str]) -> None:
    out = print
    out(f"Thư mục ảnh: {args.dir}")
    if not args.no_ftp:
        out("")
        out("Nhập vào máy ảnh (Network menu > Connect to FTP server > Network settings > Create profile):")
        out("  Server type     : FTP")
        if len(addresses) > 1:
            address = "(một trong các IP bên dưới, cùng mạng với máy ảnh)"
        else:
            address = addresses[0] if addresses else "<IP của máy tính này>"
        out(f"  Address         : {address}")
        out(f"  Port            : {args.ftp_port}")
        out("  Anonymous login : tắt")
        out(f"  User            : {args.user}")
        out(f"  Password        : {args.password}")
        out("  PASV mode       : ON")
        out("  Folder          : /")
        out("  Rồi bật Options > Auto upload và Upload RAW + JPEG as > JPEG only.")
    else:
        out("")
        out("Chế độ --no-ftp: chỉ xem ảnh. Trỏ FTP server khác (ví dụ IIS) vào đúng thư mục trên.")
    out("")
    out("Mở trình xem trên máy tính, điện thoại hoặc iPad cùng mạng:")
    for ip in addresses:
        out(f"  http://{ip}:{args.http_port}")
    out(f"  http://localhost:{args.http_port}")
    out("")
    for line in firewall_help(args):
        out(line)
    out("")
    out("Nhấn Ctrl+C để dừng.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Nhận ảnh JPEG từ Nikon Z5II qua FTP và xem ngay trên trình duyệt.")
    p.add_argument("--dir", type=Path, help="thư mục lưu ảnh, bỏ qua hộp thoại chọn thư mục")
    p.add_argument("--no-dialog", action="store_true", help="không hiện hộp thoại chọn thư mục, dùng thư mục lần trước (cho ssh/không có màn hình)")
    p.add_argument("--ftp-port", type=int, default=2121)
    p.add_argument("--http-port", type=int, default=8080)
    p.add_argument("--user", default="nikon")
    p.add_argument("--password", help="mật khẩu FTP (mặc định: đọc hoặc tạo ngẫu nhiên trong ~/.nikon-tether.json)")
    p.add_argument("--passive-ports", type=parse_port_range, default=parse_port_range("60000-60100"))
    p.add_argument("--no-ftp", action="store_true", help="chỉ chạy trình xem và theo dõi thư mục")
    p.add_argument("--open", action="store_true", help="tự mở trình xem trong trình duyệt khi đã sẵn sàng")
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace", line_buffering=True)
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    args.dir = resolve_photo_dir(args, CONFIG_PATH)
    if not args.no_ftp:
        args.password = resolve_password(args.password, CONFIG_PATH)
    library = PhotoLibrary(args.dir)
    library.scan()

    prerenderer = Prerenderer(library)
    prerenderer.start()
    services = [prerenderer]
    try:
        if args.no_ftp:
            watcher = FolderWatcher(library)
            watcher.start()
            services.append(watcher)
        else:
            from nikon_tether.ftp import FtpService

            ftp = FtpService(library, args.user, args.password, port=args.ftp_port, passive_ports=args.passive_ports)
            ftp.start()
            services.append(ftp)
        # An external FTP server keeps writing to the folder it was set up with, so switching would split the shoot.
        remember = None if args.no_ftp else functools.partial(save_last_dir, CONFIG_PATH)
        viewer = ViewerServer(library, port=args.http_port, on_folder_changed=remember)
        viewer.start()
        services.append(viewer)
    except OSError as err:
        print(f"Không khởi động được (cổng đang bận?): {err}", file=sys.stderr)
        for service in reversed(services):
            service.stop()
        return 1

    print_instructions(args, local_ipv4_addresses())
    print(f"Đã có {len(library.list())} ảnh trong thư mục.")
    if args.open:
        webbrowser.open(f"http://localhost:{args.http_port}")
    stop = threading.Event()
    try:
        # A bare wait() cannot be interrupted by Ctrl+C on Windows.
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        print("\nĐang dừng…")
    for service in reversed(services):
        service.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
