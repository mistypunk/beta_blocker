"""Click-through, always-on-top window that paints censor styles over regions.

The window is clipped with a shape mask to the censored areas, so it works with or
without a compositor (plain X11 window managers such as i3 included), unlike per-pixel
translucency. The trade-off is hard (non-antialiased) shape edges.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage, QPainter, QRegion, QScreen
from PySide6.QtWidgets import QWidget

from .config import Style
from .styles import paint_region, shape_region
from .tracker import Rect


@dataclass(frozen=True)
class RegionView:
    rect: Rect  # physical pixels relative to the monitor
    patch: QImage | None = None


def to_logical(rects: list[Rect], device_pixel_ratio: float) -> list[QRect]:
    """Convert physical frame pixels to Qt logical coordinates, rounding outward."""
    out = []
    for x, y, w, h in rects:
        x1, y1 = int(x / device_pixel_ratio), int(y / device_pixel_ratio)
        x2 = -int(-(x + w) // device_pixel_ratio)
        y2 = -int(-(y + h) // device_pixel_ratio)
        out.append(QRect(x1, y1, x2 - x1, y2 - y1))
    return out


class OverlayWindow(QWidget):
    def __init__(self, screen: QScreen, style: Style):
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
            # Keeps tiling window managers (i3, sway) from managing the overlay.
            | Qt.WindowType.X11BypassWindowManagerHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Beta Blocker overlay")
        self._screen = screen
        self._style = style
        self._views: list[tuple[QRect, QImage | None]] = []
        self.setGeometry(screen.geometry())

    def set_style(self, style: Style) -> None:
        self._style = style
        self._apply_mask()
        self.update()

    def set_regions(self, views: list[RegionView]) -> None:
        rects = to_logical([v.rect for v in views], self._screen.devicePixelRatio())
        self._views = [(r, v.patch) for r, v in zip(rects, views)]
        if not self._views:
            # An empty mask means "no mask" in Qt, so hide the window instead.
            self.hide()
            return
        self._apply_mask()
        if not self.isVisible():
            self.setGeometry(self._screen.geometry())
            self.show()
        self.raise_()
        self.update()

    def _apply_mask(self) -> None:
        if not self._views:
            return
        region = QRegion()
        for rect, _ in self._views:
            region = region.united(shape_region(rect, self._style.shape))
        self.setMask(region)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        for rect, patch in self._views:
            paint_region(painter, rect, self._style, patch)
