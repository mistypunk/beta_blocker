"""Censor styles: rendering shared by the screen overlay and the settings preview.

Content-based styles (pixelate, blur) need the pixels under the region; they are
computed off the UI thread by `make_patch` and drawn by `paint_region`.
"""

from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QRegion

from .config import Style


def needs_content(style: Style) -> bool:
    return style.kind in ("pixelate", "blur")


def make_patch(snapshot_bgr: np.ndarray | None, style: Style) -> QImage | None:
    """Render the styled pixels for content-based styles. Safe to call from any thread."""
    if snapshot_bgr is None or snapshot_bgr.size == 0 or not needs_content(style):
        return None
    h, w = snapshot_bgr.shape[:2]
    size = max(2, int(style.block_size))
    if style.kind == "pixelate":
        small = cv2.resize(snapshot_bgr, (max(1, w // size), max(1, h // size)), interpolation=cv2.INTER_AREA)
        out = cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)
    else:
        # Downscale, blur, upscale: strong and cheap regardless of region size.
        factor = max(2, size // 3)
        small = cv2.resize(snapshot_bgr, (max(1, w // factor), max(1, h // factor)), interpolation=cv2.INTER_AREA)
        k = 2 * max(1, min(small.shape[:2]) // 6) + 1
        small = cv2.GaussianBlur(small, (k, k), 0)
        out = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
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


def paint_region(painter: QPainter, rect: QRect, style: Style, patch: QImage | None) -> None:
    """Paint one censored area. Callers clip to the shape (mask or clip path)."""
    base = QColor(style.color)
    if style.kind in ("pixelate", "blur"):
        if patch is not None:
            painter.drawImage(rect, patch)
        else:
            painter.fillRect(rect, base)
    elif style.kind == "stripes":
        painter.fillRect(rect, base)
        painter.save()
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        band = max(8, min(rect.width(), rect.height()) // 6)
        pen = QPen(QColor(style.color2), band)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        span = rect.width() + rect.height()
        for offset in range(-rect.height(), span, band * 2):
            x = rect.left() + offset
            painter.drawLine(x, rect.bottom() + band, x + rect.height() + 2 * band, rect.top() - band)
        painter.restore()
    elif style.kind == "sticker":
        painter.fillRect(rect, base)
        text = style.sticker.strip() or "✕"
        font = QFont()
        font.setPixelSize(max(10, int(min(rect.width(), rect.height()) * (0.6 if len(text) <= 2 else 0.28))))
        font.setBold(True)
        painter.save()
        painter.setFont(font)
        painter.setPen(QColor(style.color2))
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)
        painter.restore()
    else:
        painter.fillRect(rect, base)
