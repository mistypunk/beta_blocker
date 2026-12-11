"""Censor styles on screen: rendering shared by the overlay and the settings preview.

Content-based styles (mosaic, scanline, glitch, ascii) are rendered from the pixels
under the region by `brand_render`, off the UI thread (`make_patch`). The redact and
stamp styles are painted with QPainter so the β stays crisp at any size.
"""

from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QRegion

from . import theme
from .brand_render import ANIMATED_KINDS, CONTENT_KINDS, render
from .config import Style


def needs_content(style: Style) -> bool:
    return style.kind in CONTENT_KINDS


def is_animated(style: Style) -> bool:
    return style.kind in ANIMATED_KINDS


def make_patch(snapshot_bgr: np.ndarray | None, style: Style, t: float = 0.0) -> QImage | None:
    """Render the styled pixels for content-based styles. Safe to call from any thread."""
    if snapshot_bgr is None or snapshot_bgr.size == 0 or not needs_content(style):
        return None
    out = render(snapshot_bgr, style.kind, color=style.color, color2=style.color2,
                 strength=style.block_size, text=style.sticker, t=t)
    h, w = out.shape[:2]
    rgb = np.ascontiguousarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))
    return QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


def shape_region(rect: QRect, shape: str) -> QRegion:
    """Window-mask region for one censored area."""
    if shape == "ellipse":
        return QRegion(rect, QRegion.RegionType.Ellipse)
    if shape == "rounded":
        path = QPainterPath()
        radius = min(rect.width(), rect.height()) * 0.22
        path.addRoundedRect(QRectF(rect), radius, radius)
        return QRegion(path.toFillPolygon().toPolygon())
    return QRegion(rect)


def _beta(painter: QPainter, rect: QRectF, color: QColor) -> None:
    painter.setPen(color)
    painter.setFont(theme.font(theme.DISPLAY, max(8, int(rect.height())), QFont.Weight.Bold))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "β")


def paint_region(painter: QPainter, rect: QRect, style: Style, patch: QImage | None) -> None:
    """Paint one censored area. Callers clip to the shape (mask or clip path)."""
    base, accent = QColor(style.color), QColor(style.color2)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    if style.kind == "redact":
        painter.fillRect(rect, base)
        border = max(2, min(rect.width(), rect.height()) // 40)
        pen = QPen(accent, border)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        half = border / 2
        painter.drawRect(QRectF(rect).adjusted(half, half, -half, -half))
        size = max(12, min(rect.width(), rect.height()) // 4)
        corner = QRectF(rect.right() - size - border * 2, rect.bottom() - size - border * 2, size, size)
        _beta(painter, corner, accent)
    elif style.kind == "stamp":
        painter.fillRect(rect, accent)
        side = min(rect.width(), rect.height())
        glyph = QRectF(rect.x(), rect.y() + rect.height() * 0.08, rect.width(), side * 0.58)
        _beta(painter, glyph, base)
        text = (style.sticker or "").strip().upper()[:16]
        if text and rect.height() >= 40:
            painter.setFont(theme.font(theme.PIXEL, max(8, min(int(side * 0.11), int(rect.width() / max(4, len(text)) * 1.3)))))
            painter.setPen(base)
            painter.drawText(QRectF(rect.x(), glyph.bottom(), rect.width(), rect.height() * 0.25),
                             Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, text)
    elif patch is not None:
        painter.drawImage(rect, patch)
    else:
        # Content style without pixels yet (e.g. preview before a snapshot): a neutral block.
        painter.fillRect(rect, QColor(theme.VOID))
        painter.fillRect(QRect(rect.x(), rect.y() + rect.height() // 2 - 2, rect.width(), 4), accent)
    painter.restore()
