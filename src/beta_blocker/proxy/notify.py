"""Quiet desktop notifications: one summary at most every `interval` seconds."""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time

log = logging.getLogger(__name__)


class Notifier:
    """Collects "something was censored" events and shows at most one notification per interval."""

    def __init__(self, interval: float = 10.0, send=None):
        self.interval = interval
        self._send = send or self._notify_send
        self._lock = threading.Lock()
        self._last = 0.0
        self._pending: list[tuple[str, str]] = []
        self._timer: threading.Timer | None = None

    def censored(self, host: str, kind: str) -> None:
        with self._lock:
            self._pending.append((host, kind))
            if self._timer is not None:
                return
            wait = max(0.0, self._last + self.interval - time.monotonic())
            self._timer = threading.Timer(wait, self._flush)
            self._timer.daemon = True
            self._timer.start()

    def notice(self, text: str) -> None:
        """An immediate message about the proxy itself (not about censored content)."""
        try:
            self._send("Beta Blocker", text)
        except Exception:
            log.debug("notification failed", exc_info=True)

    def _flush(self) -> None:
        with self._lock:
            pending, self._pending, self._timer = self._pending, [], None
            self._last = time.monotonic()
        if not pending:
            return
        hosts = sorted({h for h, _ in pending})
        shown = ", ".join(hosts[:3]) + (f" +{len(hosts) - 3}" if len(hosts) > 3 else "")
        n = len(pending)
        videos = sum(1 for _, k in pending if k == "video")
        what = f"{n} item(s)" + (f" ({videos} video)" if videos else "")
        try:
            self._send("Beta Blocker", f"Censored {what} from {shown}")
        except Exception:
            log.debug("notification failed", exc_info=True)

    @staticmethod
    def _notify_send(title: str, body: str) -> None:
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", "-a", "Beta Blocker", "-t", "4000", "-i", "dialog-information",
                            title, body], capture_output=True, timeout=5)
