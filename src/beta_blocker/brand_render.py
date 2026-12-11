"""Beta Blocker censor styles, rendered with NumPy/OpenCV only (no Qt).

Used directly by the proxy mode and, for content-based styles, by the screen overlay.
Every renderer takes the BGR pixels of the region and returns a BGR image of the same
size. The pixel-art β is the brand mark; it is drawn from a bitmap so no font is needed.
"""

from __future__ import annotations

import zlib

import cv2
import numpy as np

BRAND_KINDS = ("redact", "mosaic", "scanline", "glitch", "ascii", "stamp")
CONTENT_KINDS = ("mosaic", "scanline", "glitch", "ascii")
"""Styles built from the pixels under the region."""
ANIMATED_KINDS = ("glitch",)

VOID = (10, 7, 7)          # #07070A in BGR
PINK = (147, 46, 255)      # #FF2E93
PINK_SOFT = (198, 140, 255)  # #FF8CC6
VIOLET = (255, 40, 80)     # glitch channel split companion

BETA_BITMAP = np.array([[c == "#" for c in row] for row in (
    "....####....",
    "...#....#...",
    "...#....#...",
    "...#...#....",
    "...####.....",
    "...#...##...",
    "...#.....#..",
    "...#.....#..",
    "...#....#...",
    "...#####....",
    "...#........",
    "..#.........",
)], dtype=bool)


def hex_to_bgr(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    if len(c) != 6:
        return VOID
    r, g, b = (int(c[i : i + 2], 16) for i in (0, 2, 4))
    return b, g, r


def stamp_beta(img: np.ndarray, x: int, y: int, height: int, color) -> None:
    """Draw the pixel-art β with its top-left at (x, y), `height` pixels tall (in place)."""
    cell = max(1, height // BETA_BITMAP.shape[0])
    glyph = np.kron(BETA_BITMAP, np.ones((cell, cell), dtype=bool))
    gh, gw = glyph.shape
    h, w = img.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(w, x + gw), min(h, y + gh)
    if x1 <= x0 or y1 <= y0:
        return
    sub = glyph[y0 - y : y1 - y, x0 - x : x1 - x]
    img[y0:y1, x0:x1][sub] = color


def _seed(roi: np.ndarray) -> int:
    return zlib.crc32(np.ascontiguousarray(roi[::8, ::8]).tobytes())


# ---------------------------------------------------------------------- styles


def redact(roi: np.ndarray, fill=VOID, accent=PINK) -> np.ndarray:
    h, w = roi.shape[:2]
    out = np.empty_like(roi)
    out[:] = fill
    border = max(2, min(w, h) // 40)
    cv2.rectangle(out, (0, 0), (w - 1, h - 1), accent, border)
    size = max(12, min(w, h) // 4)
    stamp_beta(out, w - size - border * 3, h - size - border * 3, size, accent)
    return out


def mosaic(roi: np.ndarray, cell: int = 18, accent=PINK) -> np.ndarray:
    h, w = roi.shape[:2]
    cell = max(4, cell)
    small = cv2.resize(roi, (max(1, w // cell), max(1, h // cell)), interpolation=cv2.INTER_AREA)
    out = cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST).astype(np.float32)
    out = out * 0.62 + np.array(accent, np.float32) * 0.38
    out = out.astype(np.uint8)
    gx = max(1, w // max(1, w // cell))
    gy = max(1, h // max(1, h // cell))
    out[:, ::gx] = (out[:, ::gx] * 0.6).astype(np.uint8)
    out[::gy, :] = (out[::gy, :] * 0.6).astype(np.uint8)
    return out


def scanline(roi: np.ndarray, strength: int = 18, accent=PINK) -> np.ndarray:
    h, w = roi.shape[:2]
    factor = max(4, strength // 2)
    small = cv2.resize(roi, (max(1, w // factor), max(1, h // factor)), interpolation=cv2.INTER_AREA)
    k = 2 * max(1, min(small.shape[:2]) // 5) + 1
    small = cv2.GaussianBlur(small, (k, k), 0)
    out = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32) * 0.72
    gray = out.mean(axis=2, keepdims=True)
    out = out * 0.55 + gray * 0.45                     # desaturate
    lines = out[::3]
    out[::3] = lines * 0.55 + np.array(accent, np.float32) * 0.45
    return np.clip(out, 0, 255).astype(np.uint8)


def glitch(roi: np.ndarray, intensity: int = 18, t: float = 0.0, accent=PINK) -> np.ndarray:
    h, w = roi.shape[:2]
    rng = np.random.default_rng(_seed(roi) + int(t * 12))
    # Glitch an already unrecognizable version: coarse pixelation first, then the bands.
    cells = max(6, min(w, h) // max(8, intensity // 2))
    coarse = cv2.resize(roi, (max(1, w // cells), max(1, h // cells)), interpolation=cv2.INTER_AREA)
    roi = cv2.resize(coarse, (w, h), interpolation=cv2.INTER_NEAREST)
    out = np.empty_like(roi)
    out[:] = VOID
    bands = max(6, h // 14)
    edges = np.linspace(0, h, bands + 1).astype(int)
    max_shift = max(4, int(w * min(0.35, intensity / 60)))
    for i in range(bands):
        y0, y1 = edges[i], edges[i + 1]
        shift = int(rng.integers(-max_shift, max_shift + 1))
        band = np.roll(roi[y0:y1], shift, axis=1).astype(np.float32)
        tint = accent if i % 2 else VIOLET
        band = band * 0.45 + np.array(tint, np.float32) * (0.55 if i % 2 else 0.3)
        out[y0:y1] = np.clip(band, 0, 255).astype(np.uint8)
    # Channel split: offset the red channel.
    split = max(2, w // 40)
    out[:, split:, 2] = out[:, :-split, 2]
    for _ in range(4):                                  # dropout bars
        y = int(rng.integers(0, h))
        out[y : y + max(1, h // 60)] = VOID
    return out


_SHADES = [
    np.zeros((4, 4), bool),                                                      # " "
    np.array([[1, 0, 0, 0], [0, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 0]], bool),    # ░
    np.array([[1, 0, 1, 0], [0, 1, 0, 1], [1, 0, 1, 0], [0, 1, 0, 1]], bool),    # ▒
    np.array([[1, 1, 1, 0], [1, 1, 0, 1], [1, 0, 1, 1], [0, 1, 1, 1]], bool),    # ▓
    np.ones((4, 4), bool),                                                       # █
]


def ascii_shade(roi: np.ndarray, cell: int = 18, accent=PINK) -> np.ndarray:
    """Terminal shade blocks (░▒▓█) in pink on black, from the region's brightness."""
    h, w = roi.shape[:2]
    cell = max(6, cell // 2 * 2)
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    cols, rows = max(1, w // cell), max(1, h // cell)
    lum = cv2.resize(gray, (cols, rows), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    out = np.empty_like(roi)
    out[:] = VOID
    dot = max(1, cell // 4)
    for r in range(rows):
        for c in range(cols):
            level = min(len(_SHADES) - 1, int(lum[r, c] * len(_SHADES)))
            pattern = np.kron(_SHADES[level], np.ones((dot, dot), bool))
            y0, x0 = r * cell, c * cell
            ph, pw = min(pattern.shape[0], h - y0), min(pattern.shape[1], w - x0)
            color = PINK_SOFT if level >= 3 else accent
            out[y0 : y0 + ph, x0 : x0 + pw][pattern[:ph, :pw]] = color
    return out


def stamp(roi: np.ndarray, text: str = "BLOCKED", fill=PINK, ink=VOID) -> np.ndarray:
    h, w = roi.shape[:2]
    out = np.empty_like(roi)
    out[:] = fill
    size = max(12, int(min(w, h) * 0.5))
    gw = size * BETA_BITMAP.shape[1] // BETA_BITMAP.shape[0]
    stamp_beta(out, (w - gw) // 2, int(h * 0.12), size, ink)
    text = (text or "").strip().upper()[:16]
    if text and h >= 40:
        scale = max(0.3, min(w / (len(text) * 22.0), h / 120.0))
        thick = max(1, int(scale * 2))
        (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
        cv2.putText(out, text, ((w - tw) // 2, min(h - 4, int(h * 0.12) + size + th + 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, scale, ink, thick, cv2.LINE_AA)
    return out


def render(roi: np.ndarray, kind: str, *, color: str = "#07070a", color2: str = "#ff2e93",
           strength: int = 18, text: str = "BLOCKED", t: float = 0.0) -> np.ndarray:
    """Render one brand style for a BGR region."""
    c1, c2 = hex_to_bgr(color), hex_to_bgr(color2)
    if kind == "redact":
        return redact(roi, fill=c1, accent=c2)
    if kind == "mosaic":
        return mosaic(roi, strength, accent=c2)
    if kind == "scanline":
        return scanline(roi, strength, accent=c2)
    if kind == "glitch":
        return glitch(roi, strength, t, accent=c2)
    if kind == "ascii":
        return ascii_shade(roi, strength, accent=c2)
    if kind == "stamp":
        return stamp(roi, text, fill=c2, ink=c1)
    raise ValueError(f"unknown style: {kind}")
