"""On-screen censoring (overlay + detection worker) that can be switched on and off at runtime."""

from __future__ import annotations

import copy
import logging

from PySide6.QtWidgets import QApplication

from censor_core import CensorEngine

from .capture import list_monitors
from .config import Settings
from .overlay import OverlayWindow
from .winapi import exclude_from_capture
from .worker import DetectionWorker

log = logging.getLogger(__name__)


class ScreenCensor:
    """Owns one overlay per monitor and the detection worker while it is running."""

    def __init__(self, qt_app: QApplication, engine: CensorEngine):
        self.qt_app = qt_app
        self.engine = engine
        self.overlays: dict[int, OverlayWindow] = {}
        self.worker: DetectionWorker | None = None

    @property
    def running(self) -> bool:
        return self.worker is not None

    def start(self, settings: Settings) -> bool:
        """Returns False (and stays off) when no monitor could be set up."""
        if self.running:
            return True
        from .app import match_screen  # local import: app pulls in the whole screen-mode UI

        try:
            monitors = list_monitors()
        except Exception:
            log.exception("could not list monitors")
            return False
        overlays: dict[int, OverlayWindow] = {}
        in_capture: dict[int, bool] = {}
        for m in monitors:
            screen = match_screen(m, self.qt_app.screens())
            if screen is None:
                log.warning("no Qt screen matches monitor %d (%s); skipping it", m.index, m.name)
                continue
            win = OverlayWindow(screen, settings.style)
            hidden = exclude_from_capture(int(win.winId()))
            overlays[m.index] = win
            in_capture[m.index] = not hidden
        if not overlays:
            return False
        active = [m for m in monitors if m.index in overlays]
        worker = DetectionWorker(self.engine, active, settings, in_capture,
                                 overlay_window_ids={int(w.winId()) for w in overlays.values()})
        worker.regions_ready.connect(lambda idx, views: overlays[idx].set_regions(views))
        self.overlays, self.worker = overlays, worker
        worker.start()
        log.info("screen censoring on (%d monitor(s))", len(overlays))
        return True

    def apply(self, settings: Settings) -> None:
        if self.worker is None:
            return
        self.worker.apply_settings(settings)
        for win in self.overlays.values():
            win.set_style(copy.deepcopy(settings.style))

    def stop(self) -> None:
        worker, overlays = self.worker, self.overlays
        self.worker, self.overlays = None, {}
        if worker is not None:
            worker.stop()
            worker.wait(3000)
        for w in overlays.values():
            w.close()
        if worker is not None:
            log.info("screen censoring off")
