"""Keeps censored regions glued to their content between detector runs.

The detector is slow (tens to hundreds of ms per frame), so it only finds regions.
Between detections every region is moved with its content (`motion.estimate_motion`)
at the capture rate, which keeps the overlay aligned while scrolling or during video.

Detections arrive late: they describe a frame captured before the current one. Each
region keeps a short history of where it was, so a late detection is matched against
the region's position *at the detection's frame* and then moved by however much the
region moved since. Unmatched detections are moved forward with a motion estimate,
or dropped if that is impossible (the next detector pass will find them again).

When moving content slides under something static (a browser toolbar, a chat header),
the region's surroundings suddenly look still while the content behind it keeps moving.
The region then follows the still-moving content and is clipped at the edge where the
static area begins, disappearing as its content does.

Release rules depend on whether the overlay appears in our own captures:

* Excluded from capture (Windows 10 2004+): the detector sees the real content, so a
  region also needs periodic re-detection (`confirm_timeout`).
* Visible in capture (X11): the detector only sees our own block and cannot confirm a
  covered region. Regions live while they can be tracked; after `recheck_after`
  seconds without a detection (`flat_recheck_after` when their surroundings are flat
  and untrackable) they are released once so the detector can look again.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from itertools import count

import numpy as np

from censor_core import Detection

from .motion import COVER_GAP, Motion, RectF, estimate_motion

Rect = tuple[int, int, int, int]  # x, y, w, h in frame pixels

MOVING_SPEED = 80.0
"""px/s above which a region counts as moving (for the slide-under rule)."""


@dataclass
class Clip:
    """A static edge the region's content is sliding under: keep only the part beyond it."""

    axis: int  # 0 = x, 1 = y
    edge: float
    keep_greater: bool  # True: keep coordinates >= edge


@dataclass
class Region:
    id: int
    rect: RectF
    label: str
    created: float
    last_detected: float
    last_tracked: float
    velocity: tuple[float, float] = (0.0, 0.0)  # px/s
    snapshot: np.ndarray | None = field(default=None, repr=False)
    """BGR pixels under the region, used by content-based styles (pixelate, blur)."""
    shown: deque = field(default_factory=lambda: deque(maxlen=2), repr=False)
    """Last rects handed to the overlay (what may be covering the content in captures)."""
    history: deque = field(default_factory=lambda: deque(maxlen=90), repr=False)
    """(time, rect) samples, used to match detections made on older frames."""
    clip: Clip | None = None
    flat_since: float | None = None

    def rect_at(self, t: float) -> RectF:
        best = self.rect
        for ts, rect in reversed(self.history):
            best = rect
            if ts <= t:
                break
        return best

    def speed(self) -> float:
        return math.hypot(*self.velocity)


def iou(a: RectF, b: RectF) -> float:
    inter = _intersection(a, b)
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


def overlap_of_smaller(a: RectF, b: RectF) -> float:
    smaller = min(a[2] * a[3], b[2] * b[3])
    return _intersection(a, b) / smaller if smaller > 0 else 0.0


def _intersection(a: RectF, b: RectF) -> float:
    iw = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    ih = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return iw * ih


def pad_rect(det: Detection, padding: float, width: int, height: int) -> Rect:
    px, py = int(round(det.w * padding)), int(round(det.h * padding))
    x1, y1 = max(0, det.x - px), max(0, det.y - py)
    x2, y2 = min(width, det.x + det.w + px), min(height, det.y + det.h + py)
    return x1, y1, x2 - x1, y2 - y1


def _union(rects) -> RectF | None:
    rects = list(rects)
    if not rects:
        return None
    x0 = min(r[0] for r in rects)
    y0 = min(r[1] for r in rects)
    x1 = max(r[0] + r[2] for r in rects)
    y1 = max(r[1] + r[3] for r in rects)
    return x0, y0, x1 - x0, y1 - y0


def _crop(frame: np.ndarray, rect: RectF) -> np.ndarray | None:
    h, w = frame.shape[:2]
    x0, y0 = max(0, int(rect[0])), max(0, int(rect[1]))
    x1, y1 = min(w, int(rect[0] + rect[2])), min(h, int(rect[1] + rect[3]))
    if x1 <= x0 or y1 <= y0:
        return None
    return frame[y0:y1, x0:x1].copy()


def _unchanged_around(prev_gray: np.ndarray, curr_gray: np.ndarray, rect: RectF,
                      margin: int = 32, threshold: float = 2.0) -> bool:
    x, y, w, h = rect
    window = (x - margin, y - margin, w + 2 * margin, h + 2 * margin)
    a, b = _crop(prev_gray, window), _crop(curr_gray, window)
    if a is None or b is None:
        return False
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()) < threshold


def find_static_edge(prev_gray: np.ndarray, curr_gray: np.ndarray, rect: RectF,
                     motion: tuple[float, float], covered: RectF | None = None,
                     scan: int = 90, run: int = 6) -> Clip | None:
    """Look just ahead of a moving region for where the screen stops moving with it.

    Moving content satisfies curr(p) == prev(p - motion); a static occluder (toolbar,
    header, window edge) satisfies curr(p) == prev(p). The first run of `run` lines
    ahead of the region that clearly behave as static marks where the content starts
    sliding under. Lines whose comparison would read our own overlay are skipped.
    """
    dx, dy = motion
    axis = 0 if abs(dx) > abs(dy) else 1
    d = int(round(dx if axis == 0 else dy))
    if d == 0:
        return None
    h, w = curr_gray.shape[:2]
    x, y, rw, rh = (int(round(v)) for v in rect)
    if axis == 1:
        lines = range(y - 1, y - scan, -1) if d < 0 else range(y + rh, y + rh + scan)
        cross = slice(max(0, x), min(w, x + rw))
        limit = h
        cov = (covered[1], covered[1] + covered[3]) if covered else None
    else:
        lines = range(x - 1, x - scan, -1) if d < 0 else range(x + rw, x + rw + scan)
        cross = slice(max(0, y), min(h, y + rh))
        limit = w
        cov = (covered[0], covered[0] + covered[2]) if covered else None
    if cross.stop - cross.start < 8:
        return None

    def line_of(img: np.ndarray, i: int) -> np.ndarray:
        return (img[i, cross] if axis == 1 else img[cross, i]).astype(np.int16)

    first_static = None
    streak = 0
    for line in lines:
        if not (0 <= line < limit) or not all(0 <= line - d + k < limit for k in (-1, 0, 1)):
            break
        if cov and any(cov[0] - 2 <= line - d + k <= cov[1] + 2 for k in (-1, 0, 1)):
            streak, first_static = 0, None
            continue
        now = line_of(curr_gray, line)
        still = float(np.abs(now - line_of(prev_gray, line)).mean())
        moved = min(float(np.abs(now - line_of(prev_gray, line - d + k)).mean()) for k in (-1, 0, 1))
        if still < 3.0 and moved > still + 10.0:
            first_static = line if first_static is None else first_static
            streak += 1
            if streak >= run:
                if d < 0:
                    return Clip(axis, first_static + 1, keep_greater=True)
                return Clip(axis, first_static, keep_greater=False)
        elif moved < 3.0 and still > moved + 10.0:
            streak, first_static = 0, None  # clear evidence of moving content
        # Ambiguous lines (flat on both readings) neither start nor break a run.
    return None


def _crosses(rect: RectF, clip: Clip, tolerance: float) -> bool:
    """True if `rect` reaches more than `tolerance` px into the side the clip removes."""
    lo = rect[clip.axis]
    hi = lo + rect[clip.axis + 2]
    return lo < clip.edge - tolerance if clip.keep_greater else hi > clip.edge + tolerance


def ease_toward(current: RectF, target: RectF, shrink_rate: float, snap_distance: float = 0.6) -> RectF:
    """Move `current` toward a fresh detection with inertia: grow at once, shrink slowly.

    Each edge that must move outward (to cover more) jumps to the target immediately, so
    nothing is exposed; each edge that would move inward only moves `shrink_rate` of the
    way. A small shift therefore briefly covers both positions and then settles, instead
    of the block jumping. Large jumps (a different spot entirely) snap.
    """
    cx0, cy0, cw, ch = current
    tx0, ty0, tw, th = target
    cx1, cy1, tx1, ty1 = cx0 + cw, cy0 + ch, tx0 + tw, ty0 + th
    center_shift = math.hypot((tx0 + tx1 - cx0 - cx1) / 2, (ty0 + ty1 - cy0 - cy1) / 2)
    if center_shift > snap_distance * max(cw, ch, tw, th):
        return target

    def edge(cur: float, tgt: float, outward_is_less: bool) -> float:
        outward = tgt < cur if outward_is_less else tgt > cur
        return tgt if outward else cur + (tgt - cur) * shrink_rate

    x0, y0 = edge(cx0, tx0, True), edge(cy0, ty0, True)
    x1, y1 = edge(cx1, tx1, False), edge(cy1, ty1, False)
    return x0, y0, x1 - x0, y1 - y0


def _apply_clip(rect: RectF, clip: Clip | None) -> RectF | None:
    """Part of `rect` on the kept side of the clip edge; None if nothing remains."""
    if clip is None:
        return rect
    x, y, w, h = rect
    lo, size = (x, w) if clip.axis == 0 else (y, h)
    hi = lo + size
    if clip.keep_greater:
        lo = max(lo, clip.edge)
    else:
        hi = min(hi, clip.edge)
    if hi - lo < 1:
        return None
    return (lo, y, hi - lo, h) if clip.axis == 0 else (x, lo, w, hi - lo)


class RegionTracker:
    def __init__(
        self,
        overlay_in_capture: bool,
        padding: float = 0.15,
        lost_timeout: float = 0.35,
        confirm_timeout: float = 1.0,
        recheck_after: float = 6.0,
        flat_recheck_after: float = 1.5,
        lead_time: float = 0.08,
        shrink_rate: float = 0.25,
        jitter_px: float = 1.5,
    ):
        self.overlay_in_capture = overlay_in_capture
        self.padding = padding
        self.lost_timeout = lost_timeout
        self.confirm_timeout = confirm_timeout
        self.recheck_after = recheck_after
        self.flat_recheck_after = flat_recheck_after
        self.lead_time = lead_time
        """Seconds of motion the shown rect is stretched by, to hide display latency."""
        self.shrink_rate = shrink_rate
        """Fraction of the way an edge moves inward per detection (inertia)."""
        self.jitter_px = jitter_px
        """Tracking motion below this, on a region at rest, is treated as noise."""
        self.regions: list[Region] = []
        self._ids = count(1)

    # ------------------------------------------------------------------ per frame

    def track(self, prev_gray: np.ndarray, curr_gray: np.ndarray, dt: float, now: float) -> None:
        """Move every region with the motion of its content between two consecutive frames."""
        for r in self.regions:
            guess = (r.velocity[0] * dt, r.velocity[1] * dt)
            covered = self._covered(r)
            motion = estimate_motion(prev_gray, curr_gray, r.rect, covered=covered, guess=guess)

            if motion is not None and r.speed() > MOVING_SPEED and dt > 0:
                expected = r.speed() * dt
                if math.hypot(motion.dx, motion.dy) < 0.25 * expected:
                    behind = self._slide_under(r, prev_gray, curr_gray, covered, guess, expected)
                    if behind is not None:
                        motion = behind

            if motion is None:
                r.velocity = (r.velocity[0] * 0.5, r.velocity[1] * 0.5)
                if _unchanged_around(prev_gray, curr_gray, r.rect):
                    # Flat, still surroundings: nothing to track, but nothing moved either.
                    r.last_tracked = now
                    r.flat_since = r.flat_since if r.flat_since is not None else now
                # Otherwise content changed in place or left: hold position until lost.
                continue

            if r.speed() < MOVING_SPEED and math.hypot(motion.dx, motion.dy) < self.jitter_px:
                motion = Motion(0.0, 0.0, motion.score, motion.points)
            x, y, w, h = r.rect
            if r.clip is None and math.hypot(motion.dx, motion.dy) >= 2:
                r.clip = find_static_edge(prev_gray, curr_gray, r.rect, (motion.dx, motion.dy), covered)
            r.rect = (x + motion.dx, y + motion.dy, w, h)
            if dt > 0:
                vx, vy = motion.dx / dt, motion.dy / dt
                r.velocity = (0.5 * r.velocity[0] + 0.5 * vx, 0.5 * r.velocity[1] + 0.5 * vy)
            r.last_tracked = now
            r.flat_since = None
            r.history.append((now, r.rect))

    def add_detections(
        self,
        detections: list[Detection],
        det_bgr: np.ndarray,
        det_gray: np.ndarray,
        det_time: float,
        curr_gray: np.ndarray,
        now: float,
    ) -> None:
        """Merge detections made on an older frame (`det_*`, captured at `det_time`)."""
        h, w = curr_gray.shape[:2]
        for det in detections:
            rect = pad_rect(det, self.padding, w, h)
            if rect[2] <= 0 or rect[3] <= 0:
                continue

            match = self._match(rect, det_time)
            if match is not None:
                then = match.rect_at(det_time)
                dx, dy = match.rect[0] - then[0], match.rect[1] - then[1]
                target = (rect[0] + dx, rect[1] + dy, rect[2], rect[3])
                if match.clip is not None and _crosses(target, match.clip, tolerance=8):
                    match.clip = None  # the detector sees content on the cut side: wrong edge
                if match.speed() < MOVING_SPEED:
                    # At rest: absorb detector jitter with inertia.
                    match.rect = ease_toward(match.rect, target, self.shrink_rate)
                else:
                    # Moving: tracking already moves it smoothly; easing would stretch the
                    # block along the motion, so take the (motion-compensated) detection.
                    match.rect = target
                match.label = det.label
                match.last_detected = match.last_tracked = now
                match.flat_since = None
                match.history.append((now, match.rect))
                if not self.overlay_in_capture:
                    match.snapshot = _crop(det_bgr, rect)
                continue

            moved = self._bring_forward(rect, det_gray, curr_gray)
            if moved is None:
                continue  # cannot tell where it is now; the next detector pass will
            region = Region(
                id=next(self._ids), rect=moved, label=det.label, created=now,
                last_detected=now, last_tracked=now, snapshot=_crop(det_bgr, rect),
            )
            region.history.append((det_time, rect))
            region.history.append((now, moved))
            self.regions.append(region)
        self._merge_duplicates()

    def prune(self, now: float) -> None:
        self.regions = [r for r in self.regions if self._alive(r, now)]

    def shown_rects(self, width: int, height: int) -> list[tuple[Region, Rect]]:
        """Rects to cover now: each region stretched along its motion to absorb latency."""
        out = []
        for r in self.regions:
            x, y, rw, rh = r.rect
            lx, ly = r.velocity[0] * self.lead_time, r.velocity[1] * self.lead_time
            x0, x1 = min(x, x + lx), max(x + rw, x + rw + lx)
            y0, y1 = min(y, y + ly), max(y + rh, y + rh + ly)
            clipped = _apply_clip((x0, y0, x1 - x0, y1 - y0), r.clip)
            if clipped is None:
                continue
            cx, cy, cw, ch = clipped
            x0, y0 = max(0, int(np.floor(cx))), max(0, int(np.floor(cy)))
            x1, y1 = min(width, int(np.ceil(cx + cw))), min(height, int(np.ceil(cy + ch)))
            if x1 - x0 <= 0 or y1 - y0 <= 0:
                continue
            rect = (x0, y0, x1 - x0, y1 - y0)
            r.shown.append(rect)
            out.append((r, rect))
        return out

    def clear(self) -> None:
        self.regions.clear()

    # ------------------------------------------------------------------ internals

    def _covered(self, r: Region) -> RectF | None:
        return _union(r.shown) if self.overlay_in_capture else None

    def _slide_under(self, r: Region, prev_gray, curr_gray, covered, guess, expected):
        """If the content behind a suddenly 'stopped' region is still moving, the region is
        sliding under something static: follow that content and clip at the static edge."""
        vx, vy = r.velocity
        x, y, w, h = r.rect
        gap = COVER_GAP + 4
        axis = 0 if abs(vx) > abs(vy) else 1
        if axis == 1:
            bh = max(40.0, h * 0.6)
            band = (x, y + h + gap, w, bh) if vy < 0 else (x, y - gap - bh, w, bh)
        else:
            bw = max(40.0, w * 0.6)
            band = (x + w + gap, y, bw, h) if vx < 0 else (x - gap - bw, y, bw, h)
        motion = estimate_motion(prev_gray, curr_gray, band, covered=covered, guess=guess, margin=0.2)
        if motion is None or math.hypot(motion.dx - guess[0], motion.dy - guess[1]) > 0.5 * expected + 4:
            return None
        if r.clip is None:
            # The static area starts where the region's leading side is right now.
            if axis == 1:
                r.clip = Clip(1, y, keep_greater=True) if vy < 0 else Clip(1, y + h, keep_greater=False)
            else:
                r.clip = Clip(0, x, keep_greater=True) if vx < 0 else Clip(0, x + w, keep_greater=False)
        return motion

    def _match(self, rect: Rect, det_time: float) -> Region | None:
        best, best_score = None, 0.0
        for r in self.regions:
            then = r.rect_at(det_time)
            score = max(iou(then, rect), overlap_of_smaller(then, rect) * 0.8)
            if score > best_score:
                best, best_score = r, score
        return best if best_score >= 0.3 else None

    def _bring_forward(self, rect: Rect, det_gray, curr_gray) -> RectF | None:
        if det_gray is curr_gray:
            return rect
        motion = estimate_motion(det_gray, curr_gray, rect, margin=0.3, search=240)
        if motion is not None:
            return rect[0] + motion.dx, rect[1] + motion.dy, rect[2], rect[3]
        if _unchanged_around(det_gray, curr_gray, rect):
            return rect
        return None

    def _merge_duplicates(self) -> None:
        keep: list[Region] = []
        for r in sorted(self.regions, key=lambda r: r.last_detected, reverse=True):
            if all(overlap_of_smaller(r.rect, k.rect) < 0.6 for k in keep):
                keep.append(r)
        if len(keep) != len(self.regions):
            ids = {k.id for k in keep}
            self.regions = [r for r in self.regions if r.id in ids]

    def _alive(self, r: Region, now: float) -> bool:
        if now - r.last_tracked > self.lost_timeout:
            return False
        if r.clip is not None and _apply_clip(r.rect, r.clip) is None:
            return False  # its content has fully slid under the static area
        if r.flat_since is not None and now - r.flat_since > self.flat_recheck_after:
            return False
        if not self.overlay_in_capture:
            return now - r.last_detected <= self.confirm_timeout
        return now - r.last_detected <= self.recheck_after
