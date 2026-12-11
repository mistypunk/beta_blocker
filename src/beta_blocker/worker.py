"""Two loops: fast capture + tracking (QThread) and slow detection (background thread).

Tracking loop, at `track_fps` while anything is covered (idle rate otherwise):
    capture -> move regions with optical flow -> merge finished detections -> emit views
Detection loop, at up to `fps` cycles per second:
    take the latest captured frame -> detect -> queue results for the tracking loop

Decoupling them keeps the overlay moving with the content at capture rate even though
a detection pass takes tens to hundreds of milliseconds.
"""

from __future__ import annotations

import copy
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal

from censor_core import CensorEngine, Detection

from .capture import Monitor, ScreenGrabber
from .config import Settings, Style
from .motion import COVER_GAP
from .overlay import RegionView
from .styles import is_animated, make_patch, needs_content
from .tracker import RegionTracker

log = logging.getLogger(__name__)

IDLE_FPS = 8.0


@dataclass(frozen=True)
class Frame:
    seq: int
    time: float
    bgr: np.ndarray
    gray: np.ndarray


@dataclass(frozen=True)
class DetectionResult:
    frame: Frame
    detections: list[Detection]


class DetectionWorker(QThread):
    regions_ready = Signal(int, list)  # monitor index, list[RegionView]

    def __init__(
        self,
        engine: CensorEngine,
        monitors: list[Monitor],
        settings: Settings,
        overlay_in_capture: dict[int, bool],
        overlay_window_ids: set[int] | None = None,
    ):
        """`engine` should report every class; filtering by the user's choice happens here
        so class and threshold changes apply without reloading the model."""
        super().__init__()
        self.engine = engine
        self.monitors = monitors
        self._settings = copy.deepcopy(settings)
        self._lock = threading.Lock()
        self._trackers = {
            m.index: RegionTracker(overlay_in_capture=overlay_in_capture.get(m.index, True),
                                   padding=settings.padding)
            for m in monitors
        }
        self._latest: dict[int, Frame] = {}
        self._results: dict[int, deque[DetectionResult]] = {m.index: deque() for m in monitors}
        self._has_regions: dict[int, bool] = {m.index: False for m in monitors}
        self._region_rects: dict[int, list] = {m.index: [] for m in monitors}
        self._last_sent: dict[int, list] = {m.index: [] for m in monitors}
        self._patches: dict[int, tuple[int, tuple, object]] = {}
        self._overlay_ids = set(overlay_window_ids or ())
        self._covering: dict[int, deque[list]] = {m.index: deque(maxlen=3) for m in monitors}
        """Rect lists recently sent to each overlay (what may still be on screen)."""
        self._dirty = threading.Event()
        self._stop = threading.Event()

    # ------------------------------------------------------------------ UI thread

    def apply_settings(self, settings: Settings) -> None:
        with self._lock:
            self._settings = copy.deepcopy(settings)
        self._dirty.set()

    def stop(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------------ shared helpers

    def _current_settings(self) -> Settings:
        with self._lock:
            return self._settings

    @staticmethod
    def _enabled(settings: Settings, m: Monitor) -> bool:
        return not settings.paused and (not settings.monitors or m.index in settings.monitors)

    # ------------------------------------------------------------------ tracking loop

    def run(self) -> None:
        detector = threading.Thread(target=self._detect_loop, name="detector", daemon=True)
        detector.start()
        grabber = ScreenGrabber()
        uncover = self._make_uncover()
        prev: dict[int, Frame] = {}
        seq = 0
        try:
            while not self._stop.is_set():
                started = time.perf_counter()
                settings = self._current_settings()
                force = self._dirty.is_set()
                self._dirty.clear()
                busy = False
                for m in self.monitors:
                    tracker = self._trackers[m.index]
                    if not self._enabled(settings, m):
                        tracker.clear()
                        prev.pop(m.index, None)
                        self._has_regions[m.index] = False
                        self._send(m.index, [], force)
                        continue
                    seq += 1
                    bgr = grabber.grab(m)
                    if uncover is not None:
                        uncover.restore(bgr, (m.left, m.top), self._covered_rects(m.index, bgr.shape))
                    frame = Frame(seq, time.perf_counter(), bgr, cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))
                    with self._lock:
                        self._latest[m.index] = frame
                    self._step(m, tracker, prev.get(m.index), frame, settings, force)
                    prev[m.index] = frame
                    busy |= bool(tracker.regions)
                rate = settings.track_fps if busy else IDLE_FPS
                self._stop.wait(max(0.0, 1.0 / rate - (time.perf_counter() - started)))
        except Exception:
            log.exception("tracking loop crashed")
        finally:
            self._stop.set()
            grabber.close()
            if uncover is not None:
                uncover.close()
            detector.join(timeout=3)

    def _step(self, m: Monitor, tracker: RegionTracker, prev: Frame | None, frame: Frame,
              settings: Settings, force: bool) -> None:
        tracker.padding = settings.padding
        if prev is not None and tracker.regions:
            tracker.track(prev.gray, frame.gray, frame.time - prev.time, frame.time)
        with self._lock:
            results = list(self._results[m.index])
            self._results[m.index].clear()
        for res in results:
            tracker.add_detections(res.detections, res.frame.bgr, res.frame.gray, res.frame.time,
                                   frame.gray, frame.time)
        tracker.prune(frame.time)
        self._has_regions[m.index] = bool(tracker.regions)
        with self._lock:
            self._region_rects[m.index] = [r.rect for r in tracker.regions]

        h, w = frame.gray.shape[:2]
        style = settings.style
        views = [RegionView(rect, self._patch_for(region, style)) for region, rect in tracker.shown_rects(w, h)]
        live_ids = {r.id for r in tracker.regions}
        for rid in [k for k in self._patches if k not in live_ids and k >= 0]:
            del self._patches[rid]
        self._send(m.index, views, force)

    def _patch_for(self, region, style: Style):
        if not needs_content(style) or region.snapshot is None:
            return None
        # Animated styles get a new frame ~12 times per second.
        tick = int(time.perf_counter() * 12) if is_animated(style) else 0
        key = (style.kind, style.block_size, style.color, style.color2, tick)
        cached = self._patches.get(region.id)
        if cached and cached[0] == id(region.snapshot) and cached[1] == key:
            return cached[2]
        patch = make_patch(region.snapshot, style, t=tick / 12)
        self._patches[region.id] = (id(region.snapshot), key, patch)
        return patch

    def _send(self, index: int, views: list[RegionView], force: bool) -> None:
        signature = [(v.rect, id(v.patch)) for v in views]
        if force or signature != self._last_sent[index]:
            self._last_sent[index] = signature
            self._covering[index].append([v.rect for v in views])
            self.regions_ready.emit(index, views)

    def _make_uncover(self):
        """On X11, rebuild covered pixels from the windows below the overlay so the
        tracker and detector see real content, as with Windows capture exclusion."""
        if not self._overlay_ids or not any(t.overlay_in_capture for t in self._trackers.values()):
            return None
        from .x11_uncover import X11Uncover

        uncover = X11Uncover(self._overlay_ids)
        if not uncover.available:
            return None
        for tracker in self._trackers.values():
            tracker.overlay_in_capture = False
        log.info("X11: reading content under the overlay through Composite")
        return uncover

    def _covered_rects(self, index: int, shape) -> list:
        """Everything our overlay may be showing now, plus room for compositor shadows."""
        g = COVER_GAP + 4
        h, w = shape[:2]
        rects = {r for sent in self._covering[index] for r in sent}
        return [(max(0, x - g), max(0, y - g), min(w, x + rw + g) - max(0, x - g),
                 min(h, y + rh + g) - max(0, y - g)) for x, y, rw, rh in rects]

    # ------------------------------------------------------------------ detection loop

    def _detect_loop(self) -> None:
        last: dict[int, Frame] = {}
        try:
            while not self._stop.is_set():
                started = time.perf_counter()
                settings = self._current_settings()
                for m in self.monitors:
                    if self._stop.is_set() or not self._enabled(settings, m):
                        continue
                    with self._lock:
                        frame = self._latest.get(m.index)
                        regions = list(self._region_rects[m.index])
                    previous = last.get(m.index)
                    if frame is None or (previous is not None and frame.seq == previous.seq):
                        continue
                    tile_filter = self._tile_filter(previous, frame, regions)
                    last[m.index] = frame
                    if tile_filter is False:
                        continue  # nothing changed and nothing covered
                    t0 = time.perf_counter()
                    detections = [
                        d for d in self.engine.detect(frame.bgr, tile_size=settings.tile_size,
                                                      tile_filter=tile_filter or None)
                        if d.label in settings.classes and d.score >= settings.score_threshold
                    ]
                    log.debug("monitor %d: %d detection(s) in %.0f ms",
                              m.index, len(detections), (time.perf_counter() - t0) * 1000)
                    with self._lock:
                        self._results[m.index].append(DetectionResult(frame, detections))
                interval = 1.0 / max(settings.fps, 0.1)
                self._stop.wait(max(0.005, interval - (time.perf_counter() - started)))
        except Exception:
            log.exception("detection loop crashed")

    @staticmethod
    def _tile_filter(previous: Frame | None, frame: Frame, regions: list):
        """Which tiles need a detector pass: those that changed since the last pass, plus
        those under existing regions (so covered content keeps being re-confirmed).

        Returns None for "all tiles", False for "none", or a predicate over tiles.
        """
        if previous is None or previous.gray.shape != frame.gray.shape:
            return None
        scale = 8
        a = cv2.resize(previous.gray, None, fx=1 / scale, fy=1 / scale, interpolation=cv2.INTER_AREA)
        b = cv2.resize(frame.gray, None, fx=1 / scale, fy=1 / scale, interpolation=cv2.INTER_AREA)
        changed = np.abs(a.astype(np.int16) - b.astype(np.int16)) > 12
        if not changed.any() and not regions:
            return False

        def needed(tile) -> bool:
            x, y, w, h = tile
            if changed[y // scale : (y + h) // scale + 1, x // scale : (x + w) // scale + 1].sum() >= 2:
                return True
            return any(rx < x + w and rx + rw > x and ry < y + h and ry + rh > y for rx, ry, rw, rh in regions)

        return needed
