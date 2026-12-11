"""System tray icon shared by the screen and proxy modes."""

from __future__ import annotations

from typing import Callable

from PySide6.QtGui import QAction, QCursor, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import theme


def app_icon(paused: bool = False) -> QIcon:
    """Window/app icon. Kept for callers; the tray itself uses the pixel-art icon."""
    return theme.tray_icon(True) if paused else theme.app_icon()


class Tray:
    def __init__(self, qt_app: QApplication, window, paused: bool, on_pause: Callable[[bool], None],
                 toggles: list[tuple[str, str, bool, Callable[[bool], None]]] | None = None):
        """`toggles`: extra checkable menu entries as (key, label, checked, callback)."""
        theme.ensure_applied()
        self.icon = QSystemTrayIcon(theme.tray_icon(paused))
        self.icon.setToolTip("Beta Blocker")
        menu = QMenu()
        menu.addAction("Settings…", lambda: self._show(window))
        self.toggle_actions: dict[str, QAction] = {}
        for key, label, checked, callback in toggles or []:
            action = QAction(label, menu, checkable=True, checked=checked)
            action.toggled.connect(callback)
            menu.addAction(action)
            self.toggle_actions[key] = action
        self.pause_action = QAction("Pause", menu, checkable=True, checked=paused)
        self.pause_action.toggled.connect(on_pause)
        menu.addAction(self.pause_action)
        menu.addSeparator()
        menu.addAction("Quit", qt_app.quit)
        # No setContextMenu: left and right click both open the menu (with Quit), at the cursor.
        self.icon.activated.connect(self._on_activated)
        self.icon.show()
        self._menu = menu

    def _on_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.Context):
            self._menu.popup(QCursor.pos())

    def announce(self, detail: str) -> None:
        """Tell the user the app is running in the tray."""
        self.icon.showMessage("[β] Beta Blocker is armed", detail, theme.app_icon(), 4000)

    @staticmethod
    def _show(window) -> None:
        window.show()
        window.raise_()
        window.activateWindow()

    def update_toggle(self, key: str, checked: bool) -> None:
        action = self.toggle_actions.get(key)
        if action is not None and action.isChecked() != checked:
            action.setChecked(checked)

    def update_paused(self, paused: bool) -> None:
        self.icon.setIcon(theme.tray_icon(paused))
        self.icon.setToolTip("Beta Blocker (paused)" if paused else "Beta Blocker")
        if self.pause_action.isChecked() != paused:
            self.pause_action.setChecked(paused)


def make_tray(qt_app, window, paused: bool, on_pause, toggles=None) -> Tray | None:
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return None
    return Tray(qt_app, window, paused, on_pause, toggles)
