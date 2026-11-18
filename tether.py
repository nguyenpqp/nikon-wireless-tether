from __future__ import annotations

import argparse
import logging
import secrets
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from nikon_tether.config import ConfigFile
from nikon_tether.folder_dialog import choose_folder
from nikon_tether.library import FolderWatcher, PhotoLibrary, Prerenderer
from nikon_tether.settings import CONFLICT, InvalidSettings, Settings, parse_settings
from nikon_tether.station import Station

DEFAULT_DIR = Path.home() / "Pictures" / "NikonTether"
CONFIG_PATH = Path.home() / ".nikon-tether.json"
# Probe targets for the UDP-connect trick. No packet is sent; the OS only picks the
# outgoing interface, so a camera access point (no internet, no default route) is
# found through its own subnet.
_PROBE_TARGETS = ("8.8.8.8", "192.168.1.1", "192.168.0.1", "10.0.0.1", "172.16.0.1")
# Keyed like the config file, which also holds what the admin page saved.
DEFAULTS = {"user": "nikon", "ftp_port": 2121, "passive_ports": [60000, 60100], "http_port": 8080}
_RULES = {
    "http_port": ("--http-port", "http_port", "một số từ 1 đến 65535"),
    "ftp.user": ("--user", "user", "1 đến 32 ký tự: chữ không dấu, số, dấu . _ -; không dùng anonymous"),
    "ftp.password": ("--password", "password", "4 đến 32 ký tự ASCII, không dấu cách, không chữ có dấu"),
    "ftp.port": ("--ftp-port", "ftp_port", "một số từ 1 đến 65535"),
    "ftp.passive_ports": ("--passive-ports", "passive_ports", "THẤP-CAO với 1024 ≤ THẤP ≤ CAO ≤ 65535"),
}


def resolve_password(explicit: str | None, config: ConfigFile) -> str:
    if explicit is not None:
        return explicit
    password = config.get("password")
    if isinstance(password, str) and password:
        return password
    # Digits only: the camera's keypad makes anything else slow to type.
    password = f"{secrets.randbelow(10**8):08d}"
    config.update(password=password)
    return password


def resolve_photo_dir(args: argparse.Namespace, config: ConfigFile) -> Path:
    if args.dir is not None:
        chosen = args.dir.expanduser().resolve()
        config.update(last_dir=str(chosen))
        return chosen
    saved = config.get("last_dir")
    initial = Path(saved) if isinstance(saved, str) and Path(saved).is_dir() else DEFAULT_DIR
    chosen = None if args.no_dialog else choose_folder(initial)
    if chosen is None:
        print(f"Dùng thư mục: {initial}")
        return initial.expanduser().resolve()
    chosen = chosen.expanduser().resolve()
    config.update(last_dir=str(chosen))
    return chosen


def resolve_settings(args: argparse.Namespace, config: ConfigFile) -> Settings:
    """A flag wins for this launch only; without one, the value saved from the admin page, then the default."""

    def pick(flag, key: str):
        if flag is not None:
            return flag
        saved = config.get(key)
        return DEFAULTS[key] if saved is None else saved

    raw = {"http_port": pick(args.http_port, "http_port"), "ftp": None}
    if not args.no_ftp:
        raw["ftp"] = {
            "user": pick(args.user, "user"),
            "password": resolve_password(args.password, config),
            "port": pick(args.ftp_port, "ftp_port"),
            "passive_ports": pick(args.passive_ports, "passive_ports"),
        }
    try:
        return parse_settings(raw, ftp_enabled=not args.no_ftp)
    except InvalidSettings as err:
        lines = [f"Cài đặt không dùng được (từ dòng lệnh hoặc {config.path}):"]
        for field, code in err.errors.items():
            flag, key, rule = _RULES.get(field, ("", field, ""))
            reason = "trùng với một cổng khác" if code == CONFLICT else f"cần {rule}"
            lines.append(f"  {flag} ({key}): {reason}")
        sys.exit("\n".join(lines))


def parse_port_range(text: str) -> list[int]:
    try:
        low, high = (int(part) for part in text.split("-"))
    except ValueError:
        raise argparse.ArgumentTypeError("expected LOW-HIGH, for example 60000-60100")
    return [low, high]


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


def firewall_help(settings: Settings) -> list[str]:
    ports = [("Nikon Tether HTTP", str(settings.http_port))]
    if settings.ftp is not None:
        low, high = settings.ftp.passive_ports
        ports = [
            ("Nikon Tether FTP", str(settings.ftp.port)),
            ("Nikon Tether FTP passive", f"{low}-{high}"),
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


def print_instructions(photo_dir: Path, settings: Settings, addresses: list[str]) -> None:
    out = print
    ftp = settings.ftp
    out(f"Thư mục ảnh: {photo_dir}")
    if ftp is not None:
        out("")
        out("Nhập vào máy ảnh (Network menu > Connect to FTP server > Network settings > Create profile):")
        out("  Server type     : FTP")
        if len(addresses) > 1:
            address = "(một trong các IP bên dưới, cùng mạng với máy ảnh)"
        else:
            address = addresses[0] if addresses else "<IP của máy tính này>"
        out(f"  Address         : {address}")
        out(f"  Port            : {ftp.port}")
        out("  Anonymous login : tắt")
        out(f"  User            : {ftp.user}")
        out(f"  Password        : {ftp.password}")
        out("  PASV mode       : ON")
        out("  Folder          : /")
        out("  Rồi bật Options > Auto upload và Upload RAW + JPEG as > JPEG only.")
        out(f"  Máy ảnh phát Wi-Fi riêng (Direct connection to computer): xem các bước ở http://localhost:{settings.http_port}")
    else:
        out("")
        out("Chế độ --no-ftp: chỉ xem ảnh. Trỏ FTP server khác (ví dụ IIS) vào đúng thư mục trên.")
    out("")
    out("Mở trình xem trên máy tính, điện thoại hoặc iPad cùng mạng:")
    for ip in addresses:
        out(f"  http://{ip}:{settings.http_port}")
    out(f"  http://localhost:{settings.http_port} (trang này có thêm phần cài máy ảnh và sửa cài đặt)")
    out("")
    for line in firewall_help(settings):
        out(line)
    out("")
    out("Nhấn Ctrl+C để dừng.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Nhận ảnh JPEG từ Nikon Z5II qua FTP và xem ngay trên trình duyệt.")
    p.add_argument("--dir", type=Path, help="thư mục lưu ảnh, bỏ qua hộp thoại chọn thư mục")
    p.add_argument("--no-dialog", action="store_true", help="không hiện hộp thoại chọn thư mục, dùng thư mục lần trước (cho ssh/không có màn hình)")
    saved = "chỉ cho lần chạy này; mặc định: giá trị đã lưu từ trang quản trị, hoặc"
    p.add_argument("--ftp-port", type=int, help=f"{saved} 2121")
    p.add_argument("--http-port", type=int, help=f"{saved} 8080")
    p.add_argument("--user", help=f"{saved} nikon")
    p.add_argument("--password", help="mật khẩu FTP, chỉ cho lần chạy này (mặc định: đọc hoặc tạo ngẫu nhiên trong ~/.nikon-tether.json)")
    p.add_argument("--passive-ports", type=parse_port_range, help=f"{saved} 60000-60100")
    p.add_argument("--no-ftp", action="store_true", help="chỉ chạy trình xem và theo dõi thư mục")
    p.add_argument("--open", action="store_true", help="tự mở trình xem trong trình duyệt khi đã sẵn sàng")
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace", line_buffering=True)
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    config = ConfigFile(CONFIG_PATH)
    # A settings error stops the launch before the folder dialog takes the user's time.
    settings = resolve_settings(args, config)
    photo_dir = resolve_photo_dir(args, config)
    library = PhotoLibrary(photo_dir)
    library.scan()

    prerenderer = Prerenderer(library)
    prerenderer.start()
    services = [prerenderer]
    if args.no_ftp:
        watcher = FolderWatcher(library)
        watcher.start()
        services.append(watcher)

    def applied(new: Settings) -> None:
        print("\nĐã áp dụng cài đặt mới từ trang quản trị.")
        print_instructions(library.directory, new, local_ipv4_addresses())

    # An external FTP server keeps writing to the folder it was set up with, so switching would split the shoot.
    remember = None if args.no_ftp else (lambda directory: config.update(last_dir=str(directory)))
    station = Station(library, settings, config, local_ipv4_addresses, on_folder_changed=remember, on_applied=applied)
    try:
        station.start()
    except OSError as err:
        print(f"Không khởi động được (cổng đang bận?): {err}", file=sys.stderr)
        for service in reversed(services):
            service.stop()
        return 1
    services.append(station)

    print_instructions(photo_dir, settings, local_ipv4_addresses())
    print(f"Đã có {len(library.list())} ảnh trong thư mục.")
    if args.open:
        webbrowser.open(f"http://localhost:{settings.http_port}")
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
