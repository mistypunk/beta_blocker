"""Frame-to-frame motion estimation for a screen region.

Two stages:

1. Coarse: normalized cross-correlation of the region's surroundings (low resolution,
   masked where our overlay covers the content). Comparing a large area makes the
   match unambiguous on repetitive content such as lines of text, where purely local
   trackers lock onto the wrong line.
2. Fine: sparse Lucas-Kanade optical flow seeded with the coarse result, forward and
   backward, keeping the median displacement of the consistent points.

This follows scrolling, dragged windows and moving video content between detector runs.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

RectF = tuple[float, float, float, float]  # x, y, w, h

# Pixels around a covered area that are also ignored (compositor drop shadows, fades).
COVER_GAP = 12

COARSE_SCALE = 0.25
FINE_SCALE = 0.5
MIN_COARSE_SCORE = 0.5
TRUST_COARSE_SCORE = 0.75

_LK_PARAMS = dict(
    winSize=(15, 15),
    maxLevel=2,
    criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03),
)


@dataclass(frozen=True)
class Motion:
    dx: float
    dy: float
    score: float
    """Coarse match correlation in [-1, 1]."""
    points: int
    """Optical-flow points that agreed with the result (0 if only the coarse stage ran)."""


Box = tuple[int, int, int, int]  # x0, y0, x1, y1


def _box(x0: float, y0: float, x1: float, y1: float, w: int, h: int) -> Box:
    return max(0, int(np.floor(x0))), max(0, int(np.floor(y0))), min(w, int(np.ceil(x1))), min(h, int(np.ceil(y1)))


def _empty(b: Box) -> bool:
    return b[2] - b[0] < 8 or b[3] - b[1] < 8


def estimate_motion(
    prev_gray: np.ndarray,
    curr_gray: np.ndarray,
    rect: RectF,
    *,
    covered: RectF | None = None,
    margin: float = 0.6,
    min_margin: int = 40,
    search: int = 120,
    guess: tuple[float, float] = (0.0, 0.0),
) -> Motion | None:
    """Estimate how the content around `rect` moved from `prev_gray` to `curr_gray`.

    Args:
        rect: Region in full-resolution frame coordinates.
        covered: Area hidden by our own overlay in both frames (None if the overlay is
            excluded from capture). It is ignored, with a small gap for shadows.
        margin: Context band around `rect`, as a fraction of its larger side.
        search: Maximum motion searched, in pixels, on top of the size of `guess`.
        guess: Expected displacement (e.g. velocity * dt); widens the search.

    Returns None when the motion is not trustworthy: flat surroundings, a scene cut,
    or content that changed in place.
    """
    h, w = prev_gray.shape[:2]
    x, y, rw, rh = rect
    m = max(min_margin, margin * max(rw, rh))
    reach = search + abs(guess[0]) + abs(guess[1])

    tb = _box(x - m, y - m, x + rw + m, y + rh + m, w, h)
    sb = _box(tb[0] - reach, tb[1] - reach, tb[2] + reach, tb[3] + reach, w, h)
    if _empty(tb) or _empty(sb):
        return None
    cover = None
    if covered is not None:
        cx, cy, cw, ch = covered
        cover = (cx - COVER_GAP, cy - COVER_GAP, cx + cw + COVER_GAP, cy + ch + COVER_GAP)

    coarse = _coarse(prev_gray, curr_gray, tb, sb, cover)
    if coarse is None:
        return None
    cdx, cdy, score = coarse
    if score < MIN_COARSE_SCORE:
        return None

    fine = _fine(prev_gray, curr_gray, tb, cover, (cdx, cdy))
    if fine is not None:
        fdx, fdy, points = fine
        # The fine stage refines within the coarse quantization; reject runaway results.
        if abs(fdx - cdx) <= 2 / COARSE_SCALE and abs(fdy - cdy) <= 2 / COARSE_SCALE:
            return Motion(fdx, fdy, score, points)
    if score >= TRUST_COARSE_SCORE:
        return Motion(cdx, cdy, score, 0)
    return None


def _coarse(prev: np.ndarray, curr: np.ndarray, tb: Box, sb: Box, cover) -> tuple[float, float, float] | None:
    s = COARSE_SCALE
    templ = prev[tb[1] : tb[3], tb[0] : tb[2]]
    area = curr[sb[1] : sb[3], sb[0] : sb[2]]
    if cover is not None:
        # The overlay sits at the same screen position in the current frame; flatten it to
        # the local mean so it contributes ~nothing to the mean-subtracted correlation.
        area = area.copy()
        a = _box(cover[0] - sb[0], cover[1] - sb[1], cover[2] - sb[0], cover[3] - sb[1], area.shape[1], area.shape[0])
        area[a[1] : a[3], a[0] : a[2]] = int(area.mean())
    t_small = cv2.resize(templ, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    a_small = cv2.resize(area, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    if t_small.shape[0] > a_small.shape[0] or t_small.shape[1] > a_small.shape[1]:
        return None
    mask = np.full(t_small.shape, 255, np.uint8)
    if cover is not None:
        c = _box((cover[0] - tb[0]) * s, (cover[1] - tb[1]) * s, (cover[2] - tb[0]) * s, (cover[3] - tb[1]) * s,
                 t_small.shape[1], t_small.shape[0])
        mask[c[1] : c[3], c[0] : c[2]] = 0
    if mask.mean() < 255 * 0.15 or float(t_small[mask > 0].std()) < 2.0:
        return None  # not enough visible, textured context to match
    res = cv2.matchTemplate(a_small, t_small, cv2.TM_CCOEFF_NORMED, mask=mask)
    res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _, best, _, loc = cv2.minMaxLoc(res)
    dx = loc[0] / s + sb[0] - tb[0]
    dy = loc[1] / s + sb[1] - tb[1]
    return float(dx), float(dy), float(best)


def _fine(prev: np.ndarray, curr: np.ndarray, tb: Box, cover, guess: tuple[float, float]):
    s = FINE_SCALE
    h, w = prev.shape[:2]
    pad = 2 / COARSE_SCALE + 16
    gx, gy = guess
    wb = _box(min(tb[0], tb[0] + gx) - pad, min(tb[1], tb[1] + gy) - pad,
              max(tb[2], tb[2] + gx) + pad, max(tb[3], tb[3] + gy) + pad, w, h)
    if _empty(wb):
        return None
    p = cv2.resize(prev[wb[1] : wb[3], wb[0] : wb[2]], None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    c = cv2.resize(curr[wb[1] : wb[3], wb[0] : wb[2]], None, fx=s, fy=s, interpolation=cv2.INTER_AREA)

    def local(b) -> Box:
        return _box((b[0] - wb[0]) * s, (b[1] - wb[1]) * s, (b[2] - wb[0]) * s, (b[3] - wb[1]) * s, p.shape[1], p.shape[0])

    mask = np.zeros(p.shape, np.uint8)
    t = local(tb)
    mask[t[1] : t[3], t[0] : t[2]] = 255
    if cover is not None:
        k = local(cover)
        mask[k[1] : k[3], k[0] : k[2]] = 0

    pts = cv2.goodFeaturesToTrack(p, 40, 0.01, 4, mask=mask, blockSize=3)
    if pts is None or len(pts) < 5:
        return None
    seeded = (pts + np.array([gx * s, gy * s], np.float32)).astype(np.float32)
    nxt, st, _ = cv2.calcOpticalFlowPyrLK(p, c, pts, seeded, flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **_LK_PARAMS)
    back, st_back, _ = cv2.calcOpticalFlowPyrLK(c, p, nxt, None, **_LK_PARAMS)
    fb_error = np.linalg.norm((pts - back).reshape(-1, 2), axis=1)
    good = (st.ravel() == 1) & (st_back.ravel() == 1) & (fb_error < 0.7)
    if good.sum() < 5:
        return None
    d = (nxt - pts).reshape(-1, 2)[good] / s
    median = np.median(d, axis=0)
    inliers = np.linalg.norm(d - median, axis=1) < 2.5
    if inliers.mean() < 0.6:
        return None
    dx, dy = np.median(d[inliers], axis=0)
    return float(dx), float(dy), int(inliers.sum())
