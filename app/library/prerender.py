from __future__ import annotations

import logging
import queue
import threading

from .model import RENDITIONS, Added, FolderChanged, Inserted, Rendition, Unreadable
from .photo_library import PhotoLibrary

log = logging.getLogger(__name__)

PRERENDER_KEPT_PHOTOS = 500


class Prerenderer:
    _STOP = object()

    def __init__(self, library: PhotoLibrary):
        self.library = library
        self._events = library.subscribe_unbounded()
        self._thread = threading.Thread(target=self._run, name="prerender", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._events.put(self._STOP)
        self._thread.join(timeout=5)
        self.library.unsubscribe(self._events)

    def _run(self) -> None:
        pending: list[tuple[Rendition, str]] = []
        while True:
            try:
                event = self._events.get(block=not pending)
            except queue.Empty:
                self._render(*pending.pop())
                continue
            if event is self._STOP:
                return
            if isinstance(event, FolderChanged):
                pending = []
            elif isinstance(event, (Added, Inserted)):
                pending += [(kind, event.photo.name) for kind in reversed(RENDITIONS)]
                del pending[:-PRERENDER_KEPT_PHOTOS * len(RENDITIONS)]

    def _render(self, kind: Rendition, name: str) -> None:
        try:
            with self.library.rendition(self.library.path(name), kind):
                pass
        except (KeyError, FileNotFoundError, Unreadable):
            pass
        except Exception as err:
            log.warning("cannot render %s %s: %s", kind.dir, name, err)
