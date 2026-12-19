"""Non-blocking mtime polling for an optimizer-feed file."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .data import DatasetError, load_feed


class FrontFileWatcher(QObject):
    """Emit a fresh FrontFeed whenever the atomically replaced file changes."""

    feed_changed = Signal(object)
    error = Signal(str)

    def __init__(self, path: str | Path, interval_ms: int = 500, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path = Path(path)
        self._last_signature: tuple[int, int] | None = None
        self._last_error: str | None = None
        self._running = False
        self._timer = QTimer(self)
        self._timer.setInterval(max(50, int(interval_ms)))
        self._timer.timeout.connect(self.poll_now)

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._last_signature = None
        self._last_error = None
        self.poll_now()
        self._timer.start()

    def stop(self) -> None:
        self._running = False
        self._timer.stop()

    def poll_now(self) -> None:
        if not self._running:
            return
        try:
            stat = self.path.stat()
        except OSError as exc:
            self._report_error(f"Файл live-feed недоступен: {exc}")
            return
        signature = (stat.st_mtime_ns, stat.st_size)
        if signature == self._last_signature:
            return
        try:
            feed = load_feed(self.path)
        except DatasetError as exc:
            self._report_error(f"Не удалось обновить точки: {exc}")
            return
        self._last_signature = signature
        self._last_error = None
        self.feed_changed.emit(feed)

    def _report_error(self, message: str) -> None:
        if message != self._last_error:
            self._last_error = message
            self.error.emit(message)
