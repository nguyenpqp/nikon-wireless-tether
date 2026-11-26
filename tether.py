from __future__ import annotations

import argparse
import logging
import secrets
import sys
import threading
import webbrowser
from pathlib import Path

from app.camera.ftp import FTP_CONNECTIONS
from app.camera.settings import CONFLICT, PREVIEW_CACHE_MB, THUMB_CACHE_MB, InvalidSettings, Settings, parse_settings
from app.camera.station import Station
from app.library.model import PREVIEW, THUMB
from app.library.cache import RenditionCache
from app.library.photo_library import PhotoLibrary
from app.library.prerender import Prerenderer
from app.library.watcher import FolderWatcher
from app.server.events import ShareChanged
from app.server.servers import MAX_CONNECTIONS
from app.share.albums import Albums
from app.share.sharing import Share
from app.share.tailscale import Tailscale
from app.system.config import ConfigFile
from app.system.folder_dialog import choose_folder
from app.system.netaddr import local_ipv4_addresses

DEFAULT_DIR = Path.home() / "Pictures" / "NikonTether"
CONFIG_PATH = Path.home() / ".nikon-tether.json"
# Beside the program, so one folder holds every thumbnail and preview and deleting it frees them all.
CACHE_DIR = Path(__file__).resolve().parent / "cache"
# Keyed like the config file, which also holds what the admin page saved.
DEFAULTS = {
    "user": "nikon", "ftp_port": 2121, "passive_ports": [60000, 60100], "http_port": 8080,
    "preview_cache_mb": PREVIEW.cap >> 20, "thumb_cache_mb": THUMB.cap >> 20, "share_port": 8090,
}
_RULES = {
    "http_port": ("--http-port", "http_port", "một số từ 1 đến 65535"),
    "ftp.user": ("--user", "user", "1 đến 32 ký tự: chữ không dấu, số, dấu . _ -; không dùng anonymous"),
    "ftp.password": ("--password", "password", "4 đến 32 ký tự ASCII, không dấu cách, không chữ có dấu"),
    "ftp.port": ("--ftp-port", "ftp_port", "một số từ 1 đến 65535"),
    "ftp.passive_ports": ("--passive-ports", "passive_ports", "THẤP-CAO với 1024 ≤ THẤP ≤ CAO ≤ 65535"),
    "preview_cache_mb": ("", "preview_cache_mb", f"một số MB từ {PREVIEW_CACHE_MB[0]} đến {PREVIEW_CACHE_MB[-1]}"),
    "thumb_cache_mb": ("", "thumb_cache_mb", f"một số MB từ {THUMB_CACHE_MB[0]} đến {THUMB_CACHE_MB[-1]}"),
}


def save_or_warn(config: ConfigFile, **values) -> bool:
    """Lets a launch or a folder switch go on from a read-only home folder, using the values for this run only."""
    try:
        config.update(**values)
    except OSError as err:
        logging.warning("cannot save %s to %s, so the next launch will not remember it: %s", ", ".join(values), config.path, err)
        return False
    return True


def resolve_password(explicit: str | None, config: ConfigFile) -> str:
    if explicit is not None:
        return explicit
    password = config.get("password")
    if isinstance(password, str) and password:
        return password
    # Digits only: the camera's keypad makes anything else slow to type.
    password = f"{secrets.randbelow(10**8):08d}"
    save_or_warn(config, password=password)
    return password


def resolve_photo_dir(args: argparse.Namespace, config: ConfigFile) -> Path:
    if args.dir is not None:
        chosen = args.dir.expanduser().resolve()
        chosen.mkdir(parents=True, exist_ok=True)
        save_or_warn(config, last_dir=str(chosen))
        return chosen
    saved = config.get("last_dir")
    first_run = not (isinstance(saved, str) and saved)
    initial = DEFAULT_DIR if first_run else Path(saved)
    chosen = None if args.no_dialog else choose_folder(initial)
    if chosen is None:
        print(f"Dùng thư mục: {initial}")
        if first_run:
            initial.mkdir(parents=True, exist_ok=True)
        return initial.expanduser().resolve()
    chosen = chosen.expanduser().resolve()
    chosen.mkdir(parents=True, exist_ok=True)
    save_or_warn(config, last_dir=str(chosen))
    return chosen


def resolve_settings(args: argparse.Namespace, config: ConfigFile) -> Settings:
    """A flag wins for this launch only; without one, the value saved from the admin page, then the default."""

    def pick(flag, key: str):
        if flag is not None:
            return flag
        saved = config.get(key)
        return DEFAULTS[key] if saved is None else saved

    saved_preview, top = pick(None, "preview_cache_mb"), PREVIEW_CACHE_MB[-1]
    # Older versions allowed up to 1048576, and a cap brought down is no reason to stop the launch.
    lowered = isinstance(saved_preview, int) and saved_preview > top
    raw = {
        "http_port": pick(args.http_port, "http_port"),
        "preview_cache_mb": top if lowered else saved_preview,
        "thumb_cache_mb": pick(None, "thumb_cache_mb"),
        "ftp": None,
    }
    if not args.no_ftp:
        raw["ftp"] = {
            "user": pick(args.user, "user"),
            "password": resolve_password(args.password, config),
            "port": pick(args.ftp_port, "ftp_port"),
            "passive_ports": pick(args.passive_ports, "passive_ports"),
        }
    try:
        settings = parse_settings(raw, ftp_enabled=not args.no_ftp)
    except InvalidSettings as err:
        lines = [f"Cài đặt không dùng được (từ dòng lệnh hoặc {config.path}):"]
        for field, code in err.errors.items():
            flag, key, rule = _RULES.get(field, ("", field, ""))
            reason = "trùng với một cổng khác" if code == CONFLICT else f"cần {rule}"
            lines.append(f"  {flag} ({key}): {reason}" if flag else f"  {key}: {reason}")
        sys.exit("\n".join(lines))
    if lowered:
        logging.warning("preview_cache_mb %d is above the new maximum, so it is lowered to %d", saved_preview, top)
        save_or_warn(config, preview_cache_mb=top)
    return settings


def resolve_share_port(args: argparse.Namespace, config: ConfigFile) -> int:
    """Album links name no port, but Funnel keeps pointing at this one across launches, so it stays put unless asked.

    A clash with another port shows on the sharing card when sharing is on, so it never stops a launch that does not share.
    """
    saved = config.get("share_port")
    port = args.share_port if args.share_port is not None else saved if saved is not None else DEFAULTS["share_port"]
    if not (isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535):
        sys.exit(f"Cổng chia sẻ album (--share-port, share_port) phải là một số từ 1 đến 65535: {port!r}")
    # Sharing that is already on keeps the port it was turned on with, so the flag is saved here, not only by turning it on.
    if args.share_port is not None and port != saved:
        save_or_warn(config, share_port=port)
    return port


def parse_port_range(text: str) -> list[int]:
    try:
        low, high = (int(part) for part in text.split("-"))
    except ValueError:
        raise argparse.ArgumentTypeError("expected LOW-HIGH, for example 60000-60100")
    return [low, high]


def firewall_help(settings: Settings, share_port: int) -> list[str]:
    ports = [("Nikon Tether HTTP", str(settings.http_port)), ("Nikon Tether album", str(share_port))]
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


def print_instructions(photo_dir: Path, settings: Settings, addresses: list[str], share_port: int) -> None:
    out = print
    ftp = settings.ftp
    out(f"Thư mục ảnh: {photo_dir}")
    if ftp is not None:
        out("")
        out("Nhập vào máy ảnh (Network menu > Connect to FTP server > Network settings > Create profile):")
        out("  Server type     : FTP")
        if len(addresses) > 1:
            out("  Address         : (một trong các IP bên dưới, cùng mạng với máy ảnh)")
            for ip in addresses:
                out(f"                    {ip}")
        else:
            out(f"  Address         : {addresses[0] if addresses else '<IP của máy tính này>'}")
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
    out(f"Mở trình xem trên máy tính này: http://localhost:{settings.http_port}")
    out("Điện thoại, iPad và máy khác xem qua link album, ở phần Chia sẻ của trình xem trên máy này.")
    out("")
    for line in firewall_help(settings, share_port):
        out(line)
    out("")
    out("Nhấn Ctrl+C để dừng.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Nhận ảnh JPEG từ máy ảnh Nikon Z có FTP qua Wi-Fi (như Z6III, Z5II) và xem ngay trên trình duyệt.")
    p.add_argument("--dir", type=Path, help="thư mục lưu ảnh, bỏ qua hộp thoại chọn thư mục")
    p.add_argument("--no-dialog", action="store_true", help="không hiện hộp thoại chọn thư mục, dùng thư mục lần trước (cho ssh/không có màn hình)")
    saved = "chỉ cho lần chạy này; mặc định: giá trị đã lưu từ trang quản trị, hoặc"
    p.add_argument("--ftp-port", type=int, help=f"{saved} 2121")
    p.add_argument("--http-port", type=int, help=f"{saved} 8080")
    p.add_argument("--user", help=f"{saved} nikon")
    p.add_argument("--password", help="mật khẩu FTP, chỉ cho lần chạy này (mặc định: đọc hoặc tạo ngẫu nhiên trong ~/.nikon-tether.json)")
    p.add_argument("--passive-ports", type=parse_port_range, help=f"{saved} 60000-60100")
    p.add_argument("--share-port", type=int, help="cổng cho link album, được lưu cho các lần sau như khi đổi ở Chia sẻ album (mặc định: giá trị đã lưu, hoặc 8090)")
    p.add_argument("--no-ftp", action="store_true", help="chỉ chạy trình xem và theo dõi thư mục")
    p.add_argument("--open", action="store_true", help="tự mở trình xem trong trình duyệt khi đã sẵn sàng")
    return p


def raise_open_file_limit() -> None:
    """macOS starts a program from Terminal with room for 256 open files, fewer than the viewer's connections need."""
    try:
        import resource
    except ImportError:
        # Windows does not count sockets as open files.
        return
    # Every connection may be sending a file, or receiving one over FTP; the viewer and the album listener each take MAX_CONNECTIONS.
    needed = 2 * (2 * MAX_CONNECTIONS + FTP_CONNECTIONS) + 64
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft == resource.RLIM_INFINITY or soft >= needed:
        return
    target = needed if hard == resource.RLIM_INFINITY else min(needed, hard)
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
    except (ValueError, OSError) as err:
        logging.warning("cannot raise the open file limit from %d: %s", soft, err)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace", line_buffering=True)
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    raise_open_file_limit()
    config = ConfigFile(CONFIG_PATH)
    # A settings error stops the launch before the folder dialog takes the user's time.
    settings = resolve_settings(args, config)
    share_port = resolve_share_port(args, config)
    try:
        photo_dir = resolve_photo_dir(args, config)
    except OSError as err:
        print(f"Không tạo được thư mục ảnh: {err}", file=sys.stderr)
        return 1
    try:
        cache = RenditionCache(CACHE_DIR)
    except OSError as err:
        print(f"Không tạo được thư mục cache {CACHE_DIR}: {err}", file=sys.stderr)
        return 1
    library = PhotoLibrary(photo_dir, cache)
    library.scan()

    # Created now so they see every photo from here on, started once the station has put the saved cache caps in force.
    services = [Prerenderer(library), FolderWatcher(library)]

    def applied(new: Settings) -> None:
        print("\nĐã áp dụng cài đặt mới từ trang quản trị.")
        print_instructions(library.directory, new, local_ipv4_addresses(), share.port)

    albums = Albums(config, library, on_change=lambda: library.notify(ShareChanged()))
    share = Share(config, albums, share_port, local_ipv4_addresses, Tailscale())

    # An external FTP server keeps writing to the folder it was set up with, so switching would split the shoot.
    remember = None if args.no_ftp else (lambda directory: save_or_warn(config, last_dir=str(directory)))
    station = Station(library, settings, config, local_ipv4_addresses, on_folder_changed=remember, on_applied=applied, share=share)
    try:
        station.start()
    except OSError as err:
        print(f"Không khởi động được (cổng đang bận?): {err}", file=sys.stderr)
        return 1
    for service in services:
        service.start()
    services.append(station)
    # After the station, so a share port that clashes with its ports shows on the sharing card instead of stopping the launch.
    share.start()
    services.append(share)

    print_instructions(photo_dir, settings, local_ipv4_addresses(), share_port)
    if library.missing:
        print(f"Không thấy thư mục ảnh {photo_dir}, nên chưa nhận ảnh. Mở trang quản trị, bấm Thử lại hoặc Chọn thư mục khác.")
    else:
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
