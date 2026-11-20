from __future__ import annotations

import re
from dataclasses import dataclass

# The cameras' own limits on these are unknown, so the rules stay inside what any camera keyboard can type.
_USER = re.compile(r"[A-Za-z0-9._-]{1,32}")
_PASSWORD = re.compile(r"[!-~]{4,32}")
PASSIVE_MIN = 1024
THUMB_CACHE_MB = range(32, 513)
PREVIEW_CACHE_MB = range(100, 1025)

INVALID = "invalid"
CONFLICT = "conflict"
IN_USE = "in_use"
HELD = "held"
UNAVAILABLE = "unavailable"
RESERVED = "reserved"
FOLDER_MISSING = "folder_missing"
FTP_DOWN = "ftp_down"


@dataclass(frozen=True)
class FtpSettings:
    user: str
    password: str
    port: int
    passive_ports: tuple[int, int]

    @property
    def passive_range(self) -> range:
        return range(self.passive_ports[0], self.passive_ports[1] + 1)


@dataclass(frozen=True)
class Settings:
    http_port: int
    ftp: FtpSettings | None
    preview_cache_mb: int
    thumb_cache_mb: int


class Busy(Exception):
    """Another settings change is still being applied."""


class InvalidSettings(ValueError):
    """errors maps a field path such as "ftp.port" to one of the codes above."""

    def __init__(self, errors: dict[str, str]):
        super().__init__(errors)
        self.errors = errors


def parse_settings(raw: object, ftp_enabled: bool) -> Settings:
    """The one gate for settings, from the command line, the config file and the web page alike."""
    errors: dict[str, str] = {}
    if not isinstance(raw, dict):
        raise InvalidSettings({"": INVALID})
    http_port = _port(raw.get("http_port"), "http_port", errors)
    preview_cache_mb = _cache_mb(raw.get("preview_cache_mb"), PREVIEW_CACHE_MB, "preview_cache_mb", errors)
    thumb_cache_mb = _cache_mb(raw.get("thumb_cache_mb"), THUMB_CACHE_MB, "thumb_cache_mb", errors)
    ftp = None
    ftp_raw = raw.get("ftp")
    if ftp_enabled != isinstance(ftp_raw, dict):
        errors["ftp"] = INVALID
    elif ftp_enabled:
        user = _text(ftp_raw.get("user"), _USER, "ftp.user", errors)
        # pyftpdlib lets "anonymous" in with any password.
        if "ftp.user" not in errors and user.lower() == "anonymous":
            errors["ftp.user"] = RESERVED
        password = _text(ftp_raw.get("password"), _PASSWORD, "ftp.password", errors)
        port = _port(ftp_raw.get("port"), "ftp.port", errors)
        passive = _passive(ftp_raw.get("passive_ports"), errors)
        if not errors:
            ftp = FtpSettings(user, password, port, passive)
            errors |= port_clashes(http_port, ftp)
    if errors:
        raise InvalidSettings(errors)
    return Settings(http_port, ftp, preview_cache_mb, thumb_cache_mb)


def parse_share_port(value: object, settings: Settings) -> int:
    """The album port lives apart from Settings, so a clash found at launch shows on the sharing card instead of stopping it."""
    errors: dict[str, str] = {}
    port = _port(value, "share_port", errors)
    if not errors and "share_port" in port_clashes(settings.http_port, settings.ftp, port):
        errors["share_port"] = CONFLICT
    if errors:
        raise InvalidSettings(errors)
    return port


def port_clashes(http_port: int, ftp: FtpSettings | None, share_port: int | None = None) -> dict[str, str]:
    """Each dialog shows only its own fields, so a clash names every field it involves."""
    errors: dict[str, str] = {}
    if ftp is not None:
        if ftp.port == http_port:
            errors["ftp.port"] = errors["http_port"] = CONFLICT
        elif ftp.port in ftp.passive_range:
            errors["ftp.passive_ports"] = CONFLICT
        elif http_port in ftp.passive_range:
            errors["ftp.passive_ports"] = errors["http_port"] = CONFLICT
    if share_port is not None:
        if share_port == http_port:
            errors["share_port"] = errors["http_port"] = CONFLICT
        elif ftp is not None and share_port == ftp.port:
            errors["share_port"] = errors["ftp.port"] = CONFLICT
        elif ftp is not None and share_port in ftp.passive_range:
            errors["share_port"] = errors["ftp.passive_ports"] = CONFLICT
    return errors


def settings_to_json(settings: Settings) -> dict:
    ftp = settings.ftp
    return {
        "http_port": settings.http_port,
        "preview_cache_mb": settings.preview_cache_mb,
        "thumb_cache_mb": settings.thumb_cache_mb,
        "ftp": None if ftp is None else {
            "user": ftp.user,
            "password": ftp.password,
            "port": ftp.port,
            "passive_ports": list(ftp.passive_ports),
        },
    }


def config_values(settings: Settings) -> dict:
    """The config file keeps flat keys, as it already did for "password"."""
    values = {"http_port": settings.http_port, "preview_cache_mb": settings.preview_cache_mb, "thumb_cache_mb": settings.thumb_cache_mb}
    if settings.ftp is not None:
        values |= {
            "user": settings.ftp.user,
            "password": settings.ftp.password,
            "ftp_port": settings.ftp.port,
            "passive_ports": list(settings.ftp.passive_ports),
        }
    return values


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _port(value, field: str, errors: dict[str, str]) -> int:
    if not (_is_int(value) and 1 <= value <= 65535):
        errors[field] = INVALID
    return value


def _cache_mb(value, allowed: range, field: str, errors: dict[str, str]) -> int:
    if not (_is_int(value) and value in allowed):
        errors[field] = INVALID
    return value


def _text(value, pattern: re.Pattern, field: str, errors: dict[str, str]) -> str:
    if not (isinstance(value, str) and pattern.fullmatch(value)):
        errors[field] = INVALID
    return value


def _passive(value, errors: dict[str, str]) -> tuple[int, int]:
    if (
        isinstance(value, list)
        and len(value) == 2
        and all(_is_int(v) for v in value)
        and PASSIVE_MIN <= value[0] <= value[1] <= 65535
    ):
        return value[0], value[1]
    errors["ftp.passive_ports"] = INVALID
    return (0, 0)
