"""The viewer page: static/index.html with css/ inlined and viewer/ and admin/ joined into one script, built once at import.

Only the admin's page, in the PC's own browser, carries admin/.
"""

from __future__ import annotations

import gzip
import hashlib
from dataclasses import dataclass
from pathlib import Path

STATIC = Path(__file__).parent.parent / "static"
STYLES = (
    "css/base.css",
    "css/photo.css",
    "css/grid.css",
    "css/dialogs.css",
    "css/screens.css",
)
# One classic script, so the files share one top-level scope and run in this order.
SCRIPTS = (
    "viewer/state.js",
    "viewer/likes.js",
    "viewer/load/photos.js",
    "viewer/load/thumbs.js",
    "viewer/grid/tiles.js",
    "viewer/lightbox/show.js",
    "viewer/lightbox/fit.js",
    "viewer/lightbox/bar.js",
    "viewer/views.js",
    "viewer/lightbox/motion.js",
    "viewer/lightbox/pointer.js",
    "viewer/keys.js",
    "viewer/sync.js",
    "admin/folder.js",
    "admin/menu.js",
    "viewer/delete.js",
    "viewer/admin-state.js",
    "admin/setup/dialog.js",
    "admin/setup/addresses.js",
    "admin/setup/form.js",
    "admin/other.js",
    "viewer/camera.js",
    "admin/share/dialog.js",
    "admin/share/albums.js",
    "viewer/events.js",
)


@dataclass(frozen=True)
class Page:
    body: bytes
    gzipped: bytes
    tag: str

    @classmethod
    def of(cls, body: bytes) -> Page:
        return cls(body, gzip.compress(body, 9, mtime=0), hashlib.sha256(body).hexdigest()[:16])

    def reply(self, accept_encoding: str | None, if_none_match: str | None) -> tuple[int, bytes, tuple[tuple[str, str], ...]]:
        zipped = _accepts_gzip(accept_encoding)
        # The two encodings are different bytes, so each has its own strong tag.
        etag = f'"{self.tag}-gzip"' if zipped else f'"{self.tag}"'
        headers = (("ETag", etag), ("Vary", "Accept-Encoding"))
        if etag in (t.strip().removeprefix("W/") for t in (if_none_match or "").split(",")):
            return 304, b"", headers
        if zipped:
            return 200, self.gzipped, (*headers, ("Content-Encoding", "gzip"))
        return 200, self.body, headers


def _accepts_gzip(header: str | None) -> bool:
    for coding in (header or "").split(","):
        name, *params = coding.split(";")
        if name.strip().lower() == "gzip":
            q = next((p.strip()[2:] for p in params if p.strip().startswith("q=")), "1")
            try:
                return float(q) > 0
            except ValueError:
                return False
    return False


def _fill(shell: str, tag: str, files: list[str]) -> str:
    empty = f"<{tag}></{tag}>"
    if shell.count(empty) != 1:
        raise RuntimeError(f"index.html must hold exactly one {empty}")
    return shell.replace(empty, f"<{tag}>\n" + "\n".join(files) + f"</{tag}>")


def build(static: Path) -> tuple[Page, Page]:
    """The admin's page and everyone else's; fails on a listed file that is missing and on a .css or .js file in css/, viewer/ or admin/ that is not listed."""
    found = {p.relative_to(static).as_posix() for d in ("css", "viewer", "admin") for p in (static / d).rglob("*") if p.suffix in (".css", ".js") and not p.name.startswith(".")}
    listed = {*STYLES, *SCRIPTS}
    if found != listed:
        raise RuntimeError(f"page files not listed in page.py: {sorted(found - listed)}, listed but missing: {sorted(listed - found)}")
    shell = (static / "index.html").read_text("utf-8")
    styled = _fill(shell, "style", [(static / name).read_text("utf-8") for name in STYLES])
    scripts = {name: (static / name).read_text("utf-8") for name in SCRIPTS}
    viewer = [text for name, text in scripts.items() if not name.startswith("admin/")]
    return Page.of(_fill(styled, "script", list(scripts.values())).encode()), Page.of(_fill(styled, "script", viewer).encode())


ADMIN, VIEWER = build(STATIC)
