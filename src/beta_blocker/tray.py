"""System tray icon shared by the screen and proxy modes."""

from __future__ import annotations

from typing import Callable

from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import theme


def app_icon(paused: bool = False) -> QIcon:
    """Window/app icon. Kept for callers; the tray itself uses the pixel-art icon."""
    return theme.tray_icon(True) if paused else theme.app_icon()


class Tray:
    def __init__(self, qt_app: QApplication, window, paused: bool, on_pause: Callable[[bool], None]):
        theme.ensure_applied()
        self.icon = QSystemTrayIcon(theme.tray_icon(paused))
        self.icon.setToolTip("Beta Blocker")
        menu = QMenu()
        menu.addAction("Settings…", lambda: self._show(window))
        self.pause_action = QAction("Pause", menu, checkable=True, checked=paused)
        self.pause_action.toggled.connect(on_pause)
        menu.addAction(self.pause_action)
        menu.addSeparator()
        menu.addAction("Quit", qt_app.quit)
        self.icon.setContextMenu(menu)
        self.icon.activated.connect(
            lambda reason: self._show(window) if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.icon.show()
        self._menu = menu

    def announce(self, detail: str) -> None:
        """Tell the user the app is running in the tray."""
        self.icon.showMessage("[β] Beta Blocker is armed", detail, theme.app_icon(), 4000)

    @staticmethod
    def _show(window) -> None:
        window.show()
        window.raise_()
        window.activateWindow()

    def update_paused(self, paused: bool) -> None:
        self.icon.setIcon(theme.tray_icon(paused))
        self.icon.setToolTip("Beta Blocker (paused)" if paused else "Beta Blocker")
        if self.pause_action.isChecked() != paused:
            self.pause_action.setChecked(paused)


def make_tray(qt_app, window, paused: bool, on_pause) -> Tray | None:
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return None
    return Tray(qt_app, window, paused, on_pause)
