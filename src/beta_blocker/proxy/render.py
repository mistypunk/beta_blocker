"""Qt-free rendering of censor styles onto numpy images (used for pictures and video frames).

Mirrors `styles.py` (which paints onto the screen overlay) with OpenCV only, so the proxy
works headless.
"""

from __future__ import annotations

from typing import Iterable

import cv2
import numpy as np

from censor_core import Detection
from censor_core.censor import expand_box

from ..brand_render import BRAND_KINDS
from ..brand_render import render as brand_render
from ..config import Style


def hex_to_bgr(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    if len(c) != 6:
        return (17, 17, 17)
    try:
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except ValueError:
        return (17, 17, 17)
    return (b, g, r)


def _pixelate(roi: np.ndarray, size: int) -> np.ndarray:
    h, w = roi.shape[:2]
    # Cells scale with the region so small and large detections both become unrecognizable.
    cell = max(size, max(h, w) // 10)
    small = cv2.resize(roi, (max(1, w // cell), max(1, h // cell)), interpolation=cv2.INTER_AREA)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)


def _blur(roi: np.ndarray, size: int) -> np.ndarray:
    h, w = roi.shape[:2]
    factor = max(2, size // 3, max(h, w) // 40)
    small = cv2.resize(roi, (max(1, w // factor), max(1, h // factor)), interpolation=cv2.INTER_AREA)
    k = 2 * max(1, min(small.shape[:2]) // 4) + 1
    small = cv2.GaussianBlur(small, (k, k), 0)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)


def _stripes(w: int, h: int, c1, c2) -> np.ndarray:
    out = np.empty((h, w, 3), np.uint8)
    out[:] = c1
    band = max(8, min(w, h) // 6)
    for off in range(-h, w + h, band * 2):
        cv2.line(out, (off, h + band), (off + h + 2 * band, -band), c2, band, cv2.LINE_AA)
    return out


def _sticker(w: int, h: int, text: str, c1, c2) -> np.ndarray:
    out = np.empty((h, w, 3), np.uint8)
    out[:] = c1
    # OpenCV can only draw ASCII; emoji stickers fall back to a plain cross.
    text = text.strip()
    if not text or not text.isascii():
        text = "X"
    scale = max(0.3, min(w / (24.0 * max(1, len(text))), h / 30.0))
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, max(1, int(scale * 2)))
    cv2.putText(out, text, ((w - tw) // 2, (h + th) // 2), cv2.FONT_HERSHEY_SIMPLEX, scale, c2,
                max(1, int(scale * 2)), cv2.LINE_AA)
    return out


def _shape_mask(w: int, h: int, shape: str) -> np.ndarray | None:
    if shape == "ellipse":
        m = np.zeros((h, w), np.uint8)
        cv2.ellipse(m, (w // 2, h // 2), (max(1, w // 2), max(1, h // 2)), 0, 0, 360, 255, -1)
        return m
    if shape == "rounded":
        m = np.zeros((h, w), np.uint8)
        r = int(min(w, h) * 0.22)
        cv2.rectangle(m, (r, 0), (w - r - 1, h - 1), 255, -1)
        cv2.rectangle(m, (0, r), (w - 1, h - r - 1), 255, -1)
        for cx, cy in ((r, r), (w - r - 1, r), (r, h - r - 1), (w - r - 1, h - r - 1)):
            cv2.circle(m, (cx, cy), r, 255, -1)
        return m
    return None


def render_region(roi: np.ndarray, style: Style) -> np.ndarray:
    """The styled replacement for one region (same size as `roi`)."""
    if style.kind in BRAND_KINDS:
        return brand_render(roi, style.kind, color=style.color, color2=style.color2,
                            strength=style.block_size, text=style.sticker)
    h, w = roi.shape[:2]
    c1, c2 = hex_to_bgr(style.color), hex_to_bgr(style.color2)
    size = max(2, int(style.block_size))
    if style.kind == "pixelate":
        return _pixelate(roi, size)
    if style.kind == "blur":
        return _blur(roi, size)
    if style.kind == "stripes":
        return _stripes(w, h, c1, c2)
    if style.kind == "sticker":
        return _sticker(w, h, style.sticker, c1, c2)
    out = np.empty_like(roi)
    out[:] = c1
    return out


def censor_image(
    image: np.ndarray, detections: Iterable[Detection], style: Style, padding: float
) -> np.ndarray:
    """Return a copy of a BGR image with each detection covered in `style`."""
    out = image.copy()
    ih, iw = out.shape[:2]
    for det in detections:
        x1, y1, x2, y2 = expand_box(det, padding, iw, ih)
        if x2 - x1 < 2 or y2 - y1 < 2:
            continue
        roi = out[y1:y2, x1:x2]
        new = render_region(roi, style)
        mask = _shape_mask(x2 - x1, y2 - y1, style.shape)
        if mask is None:
            roi[:] = new
        else:
            cv2.copyTo(new, mask, roi)
    return out
