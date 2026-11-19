from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qs, urlsplit

FUNNEL_PORT = 443
CLI_TIMEOUT = 30
RemoteState = Literal["missing", "failed", "needs_login", "stopped", "no_https", "no_funnel", "port_blocked", "busy", "stale", "off", "on"]


@dataclass(frozen=True)
class Remote:
    state: RemoteState
    url: str | None = None
    detail: str | None = None


def find_tailscale() -> list[str] | None:
    candidates = [shutil.which("tailscale")]
    if sys.platform == "darwin":
        # The Mac app does not put its CLI on PATH unless the user asks it to.
        candidates.append("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    elif sys.platform == "win32":
        candidates.append(os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe"))
    return next(([c] for c in candidates if c and os.path.isfile(c)), None)


class Tailscale:
    def __init__(self, find: Callable[[], list[str] | None] = find_tailscale, timeout: float = CLI_TIMEOUT):
        self.find = find
        self.timeout = timeout

    def check(self, port: int, old_port: int | None = None) -> Remote:
        """old_port is where this program last pointed Funnel, which a Funnel still pointing there is left over from."""
        command = self.find()
        if command is None:
            return Remote("missing")
        try:
            status = self._json(command, "status", "--json", "--peers=false")
        except _Failed as failed:
            return Remote("failed", detail=str(failed))
        backend = status.get("BackendState")
        if backend in ("NeedsLogin", "NeedsMachineAuth"):
            return Remote("needs_login")
        if backend != "Running":
            return Remote("stopped")
        node = status.get("Self") or {}
        caps = node.get("CapMap") or {}
        # The same two checks tailscale makes before it turns Funnel on, which would otherwise wait for a browser.
        if "https" not in caps:
            return Remote("no_https")
        if "funnel" not in caps:
            return Remote("no_funnel")
        if not _funnel_port_allowed(caps):
            return Remote("port_blocked")
        host = str(node.get("DNSName") or "").rstrip(".")
        if not host:
            return Remote("failed", detail="tailscale status has no DNSName")
        try:
            serve = self._json(command, "funnel", "status", "--json")
        except _Failed as failed:
            return Remote("failed", detail=str(failed))
        return Remote(_serving(serve, host, port, old_port), url=f"https://{host}")

    def enable(self, port: int, old_port: int | None = None) -> Remote:
        remote = self.check(port, old_port)
        if remote.state == "stale":
            remote = self._switch(port, old_port, _OFF)
        if remote.state != "off":
            return remote
        return self._switch(port, old_port, ("funnel", "--bg", "--yes", f"--https={FUNNEL_PORT}", str(port)))

    def disable(self, port: int, old_port: int | None = None) -> Remote:
        remote = self.check(port, old_port)
        if remote.state not in ("on", "stale"):
            return remote
        return self._switch(port, old_port, _OFF)

    def _switch(self, port: int, old_port: int | None, args: tuple[str, ...]) -> Remote:
        try:
            self._run(self.find(), *args)
        except _Failed as failed:
            return Remote("failed", detail=str(failed))
        return self.check(port, old_port)

    def _json(self, command: list[str], *args: str) -> dict:
        out = self._run(command, *args)
        try:
            data = json.loads(out or "{}")
        except ValueError:
            raise _Failed(f"tailscale {' '.join(args)}: not JSON")
        if not isinstance(data, dict):
            raise _Failed(f"tailscale {' '.join(args)}: not a JSON object")
        return data

    def _run(self, command: list[str] | None, *args: str) -> str:
        if command is None:
            raise _Failed("tailscale is gone")
        try:
            result = subprocess.run(
                [*command, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=self.timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            raise _Failed(f"tailscale {' '.join(args)}: {err}")
        if result.returncode != 0:
            message = (result.stderr or result.stdout).strip().splitlines()
            raise _Failed(message[0] if message else f"tailscale {' '.join(args)} exited with {result.returncode}")
        return result.stdout


_OFF = ("funnel", f"--https={FUNNEL_PORT}", "--yes", "off")


class _Failed(Exception):
    pass


def _funnel_port_allowed(caps: dict) -> bool:
    for cap in caps:
        if cap.startswith("https://tailscale.com/cap/funnel-ports"):
            ports = parse_qs(urlsplit(cap).query).get("ports", [""])[0]
            for part in ports.split(","):
                low, _, high = part.partition("-")
                if low.isdigit() and int(low) <= FUNNEL_PORT <= int(high or low):
                    return True
            return False
    # tailscale itself decides when the control server names no ports.
    return True


def _on_443(config: dict, hostport: str) -> tuple[dict, dict]:
    handlers = ((config.get("Web") or {}).get(hostport) or {}).get("Handlers") or {}
    return handlers, (config.get("TCP") or {}).get(str(FUNNEL_PORT)) or {}


def _serving(serve: dict, host: str, port: int, old_port: int | None) -> RemoteState:
    hostport = f"{host}:{FUNNEL_PORT}"
    handlers, tcp = _on_443(serve, hostport)
    # A `tailscale funnel` left running in a terminal keeps its config apart from the --bg one.
    if any(any(_on_443(c, hostport)) for c in (serve.get("Foreground") or {}).values() if isinstance(c, dict)):
        return "busy"
    proxy = handlers.get("/", {}).get("Proxy") if len(handlers) == 1 else None
    if proxy == f"http://127.0.0.1:{port}" and (serve.get("AllowFunnel") or {}).get(hostport):
        return "on"
    if old_port is not None and old_port != port and proxy == f"http://127.0.0.1:{old_port}":
        return "stale"
    return "busy" if handlers or tcp else "off"
