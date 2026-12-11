"""System tray icon shared by the screen and proxy modes."""

from __future__ import annotations

from typing import Callable

from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon


def app_icon(paused: bool = False) -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(QColor(0, 0, 0, 0))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#7a7a7a" if paused else "#1c1c1c"))
    p.setPen(QColor(0, 0, 0, 0))
    p.drawRoundedRect(4, 18, 56, 28, 8, 8)
    p.setBrush(QColor("#9a9a9a" if paused else "#f5c518"))
    p.drawRoundedRect(4, 18, 56, 7, 3, 3)
    p.end()
    return QIcon(pix)


class Tray:
    def __init__(self, qt_app: QApplication, window, paused: bool, on_pause: Callable[[bool], None]):
        self.icon = QSystemTrayIcon(app_icon(paused))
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

    @staticmethod
    def _show(window) -> None:
        window.show()
        window.raise_()
        window.activateWindow()

    def update_paused(self, paused: bool) -> None:
        self.icon.setIcon(app_icon(paused))
        self.icon.setToolTip("Beta Blocker (paused)" if paused else "Beta Blocker")
        if self.pause_action.isChecked() != paused:
            self.pause_action.setChecked(paused)


def make_tray(qt_app, window, paused: bool, on_pause) -> Tray | None:
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return None
    return Tray(qt_app, window, paused, on_pause)
