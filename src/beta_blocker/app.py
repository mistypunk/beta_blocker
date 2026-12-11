"""Application entry point: settings, tray icon, one overlay per monitor, detection worker."""

from __future__ import annotations

import argparse
import copy
import logging
import signal
import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QScreen
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from censor_core import CensorEngine

from . import __version__
from .capture import Monitor, list_monitors
from .config import Settings, config_path, load_settings, save_settings
from .overlay import OverlayWindow
from .settings_window import SettingsWindow
from . import theme
from .tray import make_tray
from .winapi import exclude_from_capture
from .worker import DetectionWorker

log = logging.getLogger("beta_blocker")

# The engine reports everything above this score; the user's sensitivity filters further.
ENGINE_MIN_SCORE = 0.15


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="beta-blocker", description="Cover nudity on screen in real time.")
    p.add_argument("--settings", action="store_true", help="open the settings window on start")
    p.add_argument("--list-monitors", action="store_true", help="print monitors and exit")
    p.add_argument("--debug", action="store_true", help="verbose logging")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p.parse_args(argv)


def match_screen(monitor: Monitor, screens: list[QScreen]) -> QScreen | None:
    """Find the Qt screen that corresponds to an mss monitor."""
    for s in screens:
        if monitor.output and s.name() == monitor.output:
            return s
    for s in screens:
        g, dpr = s.geometry(), s.devicePixelRatio()
        if (round(g.x() * dpr), round(g.y() * dpr)) == (monitor.left, monitor.top):
            return s
    return None


class BetaBlockerApp:
    def __init__(self, qt_app: QApplication, settings: Settings, monitors: list[Monitor], open_settings: bool):
        self.qt_app = qt_app
        self.settings = settings
        self._save_timer = QTimer(singleShot=True, interval=600)
        self._save_timer.timeout.connect(self._save)

        self.overlays: dict[int, OverlayWindow] = {}
        overlay_in_capture: dict[int, bool] = {}
        for m in monitors:
            screen = match_screen(m, qt_app.screens())
            if screen is None:
                log.warning("no Qt screen matches monitor %d (%s); skipping it", m.index, m.name)
                continue
            win = OverlayWindow(screen, settings.style)
            hidden = exclude_from_capture(int(win.winId()))
            self.overlays[m.index] = win
            overlay_in_capture[m.index] = not hidden
            log.info("monitor %d (%dx%d %s): overlay %s capture",
                     m.index, m.width, m.height, m.name, "excluded from" if hidden else "visible in")

        engine = CensorEngine(score_threshold=ENGINE_MIN_SCORE, classes=None)
        active = [m for m in monitors if m.index in self.overlays]
        self.worker = DetectionWorker(engine, active, settings, overlay_in_capture,
                                      overlay_window_ids={int(w.winId()) for w in self.overlays.values()})
        self.worker.regions_ready.connect(lambda idx, views: self.overlays[idx].set_regions(views))

        has_tray = QSystemTrayIcon.isSystemTrayAvailable()
        self.window = SettingsWindow(settings, active, quit_on_close=not has_tray)
        self.window.settings_changed.connect(self.apply)
        self.window.quit_requested.connect(qt_app.quit)
        qt_app.aboutToQuit.connect(self.shutdown)

        self.tray = self._make_tray()
        self.worker.start()
        if open_settings or self.tray is None:
            self.show_settings()
        else:
            n = len(settings.classes)
            self.tray.announce(f"Covering {n} part{'s' if n != 1 else ''} on {len(active)} "
                               f"monitor{'s' if len(active) != 1 else ''}. Click the tray icon to change.")

    def _make_tray(self):
        tray = make_tray(self.qt_app, self.window, self.settings.paused, self._toggle_pause)
        if tray is None:
            log.info("no system tray available; the settings window stays open")
        return tray

    def show_settings(self) -> None:
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def _toggle_pause(self, paused: bool) -> None:
        self.window.set_paused(paused)  # emits settings_changed, which calls apply()

    def apply(self, settings: Settings) -> None:
        self.settings = settings
        self.worker.apply_settings(settings)
        for win in self.overlays.values():
            win.set_style(copy.deepcopy(settings.style))
        if self.tray is not None:
            self.tray.update_paused(settings.paused)
        self._save_timer.start()

    def _save(self) -> None:
        try:
            save_settings(self.settings)
        except OSError:
            log.exception("could not save settings to %s", config_path())

    def shutdown(self) -> None:
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save()
        self.worker.stop()
        self.worker.wait(3000)
        for w in self.overlays.values():
            w.close()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    monitors = list_monitors()
    if args.list_monitors:
        for m in monitors:
            print(f"{m.index}: {m.width}x{m.height}+{m.left}+{m.top} {m.name} {m.output}".rstrip())
        return 0

    settings, existed = load_settings()
    log.info("settings: %s", config_path())

    qt_app = QApplication(sys.argv[:1])
    qt_app.setApplicationName("Beta Blocker")
    qt_app.setQuitOnLastWindowClosed(False)
    theme.apply(qt_app)

    app = BetaBlockerApp(qt_app, settings, monitors, open_settings=args.settings or not existed)
    if not existed:
        app._save()

    # Let Ctrl+C / SIGTERM reach Python while the Qt event loop is running.
    signal.signal(signal.SIGINT, lambda *_: qt_app.quit())
    signal.signal(signal.SIGTERM, lambda *_: qt_app.quit())
    heartbeat = QTimer()
    heartbeat.timeout.connect(lambda: None)
    heartbeat.start(200)

    return qt_app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
