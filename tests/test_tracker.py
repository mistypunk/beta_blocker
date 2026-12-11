import cv2
import numpy as np
import pytest

from censor_core import Detection

from beta_blocker.tracker import RegionTracker, iou, pad_rect


@pytest.fixture(scope="module")
def page():
    rng = np.random.default_rng(2)
    img = np.full((3000, 1200, 3), 236, np.uint8)
    for y in range(30, 3000, 26):
        x = 40
        while x < 1100:
            w = int(rng.integers(20, 90))
            cv2.rectangle(img, (x, y), (x + w, y + 10), (60, 60, 60), -1)
            x += w + 14
    return img


DET = Detection("FEMALE_BREAST_EXPOSED", 0.9, 500, 400, 120, 100)


def gray(bgr):
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def view(page, offset, covered=None):
    """Viewport of the page scrolled by `offset`, with our overlay drawn at `covered`."""
    v = page[offset : offset + 900].copy()
    if covered is not None:
        x, y, w, h = covered
        v[y : y + h, x : x + w] = 0
    return v


def test_iou():
    assert iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0
    assert iou((0, 0, 10, 10), (20, 20, 5, 5)) == 0.0
    assert iou((0, 0, 10, 10), (5, 0, 10, 10)) == pytest.approx(50 / 150)


def test_pad_rect_clips():
    assert pad_rect(Detection("X", 1, 0, 0, 10, 10), 0.5, 12, 12) == (0, 0, 12, 12)


@pytest.mark.parametrize("overlay_in_capture", [True, False])
def test_region_follows_scroll(page, overlay_in_capture):
    t = RegionTracker(overlay_in_capture=overlay_in_capture, padding=0, lead_time=0)
    f0 = view(page, 0)
    t.add_detections([DET], f0, gray(f0), 0.0, gray(f0), now=0.0)
    (_, shown), = t.shown_rects(1200, 900)
    prev, offset, now = f0, 0, 0.0
    for _ in range(10):                      # scroll 30 px per frame at 30 fps
        offset += 30
        now += 1 / 30
        curr = view(page, offset, covered=shown if overlay_in_capture else None)
        t.track(gray(prev), gray(curr), 1 / 30, now)
        t.prune(now)
        (_, shown), = t.shown_rects(1200, 900)
        prev = curr
    (r,) = t.regions
    assert r.rect[1] == pytest.approx(400 - 300, abs=3)
    assert r.velocity[1] == pytest.approx(-900, rel=0.2)


def test_late_detection_is_moved_to_current_frame(page):
    t = RegionTracker(overlay_in_capture=True, padding=0)
    old = view(page, 0)
    now_frame = view(page, 120)                # content scrolled while the detector ran
    t.add_detections([DET], old, gray(old), 0.3, gray(now_frame), now=0.3)
    (r,) = t.regions
    assert r.rect[1] == pytest.approx(400 - 120, abs=2)
    assert r.snapshot.shape[:2] == (100, 120)


def test_detection_updates_existing_region(page):
    t = RegionTracker(overlay_in_capture=False, padding=0)
    f = view(page, 0)
    t.add_detections([DET], f, gray(f), 0.0, gray(f), now=0.0)
    moved = Detection(DET.label, 0.8, DET.x + 10, DET.y + 5, DET.w, DET.h)
    t.add_detections([moved], f, gray(f), 0.1, gray(f), now=0.1)
    (r,) = t.regions
    # Inertia: edges that must grow jump out, edges that would shrink creep in.
    x, y, w, h = r.rect
    assert (x, y) == (502.5, 401.25) and (x + w, y + h) == (630, 505)
    assert r.last_detected == 0.1


def test_static_region_on_flat_background_survives():
    flat = np.full((600, 800, 3), 200, np.uint8)
    t = RegionTracker(overlay_in_capture=True, padding=0, lost_timeout=0.2)
    t.add_detections([Detection("X", 1, 300, 200, 100, 100)], flat, gray(flat), 0.0, gray(flat), now=0.0)
    for i in range(1, 20):
        t.track(gray(flat), gray(flat), 1 / 30, i / 30)
        t.prune(i / 30)
    assert len(t.regions) == 1


def test_lost_region_is_released(page):
    t = RegionTracker(overlay_in_capture=True, padding=0, lost_timeout=0.2)
    f = view(page, 0)
    t.add_detections([DET], f, gray(f), 0.0, gray(f), now=0.0)
    noise = np.random.default_rng(3).integers(0, 256, f.shape, dtype=np.uint8)
    prev = f
    for i in range(1, 10):
        curr = noise if i % 2 else f[::-1].copy()
        t.track(gray(prev), gray(curr), 1 / 30, i / 30)
        t.prune(i / 30)
        prev = curr
    assert t.regions == []


def test_confirmation_timeout_when_overlay_excluded(page):
    t = RegionTracker(overlay_in_capture=False, padding=0, confirm_timeout=0.5)
    f = view(page, 0)
    t.add_detections([DET], f, gray(f), 0.0, gray(f), now=0.0)
    t.track(gray(f), gray(f), 0.4, 0.4); t.prune(0.4)
    assert len(t.regions) == 1
    t.track(gray(f), gray(f), 0.2, 0.6); t.prune(0.6)
    assert t.regions == []


def test_shown_rect_leads_motion():
    t = RegionTracker(overlay_in_capture=False, padding=0, lead_time=0.1)
    f = np.zeros((600, 800, 3), np.uint8)
    t.add_detections([Detection("X", 1, 300, 200, 100, 100)], f, gray(f), 0.0, gray(f), now=0.0)
    t.regions[0].velocity = (0.0, -500.0)
    ((_, rect),) = t.shown_rects(800, 600)
    assert rect == (300, 150, 100, 150)       # stretched 50 px upward, the way it moves


def test_late_detection_of_tracked_region_does_not_duplicate(page):
    """Detector ran on an old frame; the region has moved since. Same region, moved along."""
    t = RegionTracker(overlay_in_capture=True, padding=0, lead_time=0)
    f0 = view(page, 0)
    t.add_detections([DET], f0, gray(f0), 0.0, gray(f0), now=0.0)
    prev, now = f0, 0.0
    for i in range(1, 7):                       # scroll 20 px/frame, overlay follows
        now = i / 30
        (_, shown), = t.shown_rects(1200, 900)
        curr = view(page, 20 * i, covered=shown)
        t.track(gray(prev), gray(curr), 1 / 30, now)
        prev = curr
    # A detection of the same content, made on the frame at t=1/30 (offset 20 px).
    old = view(page, 20)
    late = Detection(DET.label, 0.9, DET.x, DET.y - 20, DET.w, DET.h)
    t.add_detections([late], old, gray(old), 1 / 30, gray(prev), now=now)
    (r,) = t.regions
    assert r.rect[1] == pytest.approx(400 - 120, abs=4)


def test_unplaceable_late_detection_is_dropped(page):
    t = RegionTracker(overlay_in_capture=True, padding=0)
    old = view(page, 0)
    unrelated = np.random.default_rng(9).integers(0, 256, old.shape, dtype=np.uint8)
    t.add_detections([DET], old, gray(old), 0.0, gray(unrelated), now=0.3)
    assert t.regions == []


def test_overlapping_regions_merge(page):
    t = RegionTracker(overlay_in_capture=False, padding=0)
    f = view(page, 0)
    near = Detection(DET.label, 0.8, DET.x + 15, DET.y + 10, DET.w - 20, DET.h - 20)
    t.add_detections([DET, near], f, gray(f), 0.0, gray(f), now=0.0)
    assert len(t.regions) == 1


def test_region_sliding_under_static_header_is_clipped_then_released(page):
    """Content scrolls up under a fixed toolbar: the block must not stick to the toolbar."""
    HEADER = 200
    t = RegionTracker(overlay_in_capture=True, padding=0, lead_time=0)

    def browser(offset, covered=None):
        v = view(page, offset, covered=None)
        v[HEADER:] = page[offset : offset + 900 - HEADER]
        v[:HEADER] = (60, 50, 45)
        for x in range(20, 1100, 120):
            cv2.rectangle(v, (x, 60), (x + 90, 110), (110, 100, 90), -1)
        if covered is not None:
            x, y, w, h = covered
            v[y : y + h, x : x + w] = 0
        return v

    det = Detection(DET.label, 0.9, 500, 420, 120, 100)
    f0 = browser(0)
    t.add_detections([det], f0, gray(f0), 0.0, gray(f0), now=0.0)
    prev, gone_at = f0, None
    for i in range(1, 40):                      # 15 px/frame upward
        now = i / 30
        shown = t.shown_rects(1200, 900)
        curr = browser(15 * i, covered=shown[0][1] if shown else None)
        t.track(gray(prev), gray(curr), 1 / 30, now)
        t.prune(now)
        for _, rect in t.shown_rects(1200, 900):
            assert rect[1] >= HEADER - 20, f"block drawn over the toolbar at frame {i}: {rect}"
        if not t.regions and gone_at is None:
            gone_at = i
        prev = curr
    # Content top reaches the header at offset 220 (frame ~15) and is fully under it at
    # offset 320 (frame ~21). The region must be gone shortly after.
    assert gone_at is not None and gone_at <= 26


def test_flat_untrackable_region_is_rechecked():
    flat = np.full((600, 800, 3), 200, np.uint8)
    t = RegionTracker(overlay_in_capture=True, padding=0, flat_recheck_after=0.5)
    t.add_detections([Detection("X", 1, 300, 200, 100, 100)], flat, gray(flat), 0.0, gray(flat), now=0.0)
    for i in range(1, 30):
        t.track(gray(flat), gray(flat), 1 / 30, i / 30)
        t.prune(i / 30)
    assert t.regions == []


def test_find_static_edge_locates_toolbar_bottom(page):
    from beta_blocker.tracker import find_static_edge

    HEADER = 200
    prev, curr = view(page, 0), view(page, 15)
    prev[:HEADER] = curr[:HEADER] = (60, 50, 45)
    for x in range(20, 1100, 120):
        cv2.rectangle(prev, (x, 60), (x + 90, 110), (110, 100, 90), -1)
        cv2.rectangle(curr, (x, 60), (x + 90, 110), (110, 100, 90), -1)
    clip = find_static_edge(gray(prev), gray(curr), (500, 240, 120, 100), (0, -15))
    assert clip is not None and clip.axis == 1 and clip.keep_greater
    assert clip.edge == pytest.approx(HEADER, abs=2)
    # Nothing static ahead: no edge.
    assert find_static_edge(gray(view(page, 0)), gray(view(page, 15)), (500, 400, 120, 100), (0, -15)) is None


def test_ease_toward_grows_at_once_and_shrinks_slowly():
    from beta_blocker.tracker import ease_toward

    cur = (100.0, 100.0, 100.0, 100.0)
    # Detection 10 px to the right: right edge jumps out, left edge creeps in.
    x, y, w, h = ease_toward(cur, (110.0, 100.0, 100.0, 100.0), shrink_rate=0.25)
    assert (x, x + w) == (102.5, 210.0)
    # Bigger detection: covered immediately.
    assert ease_toward(cur, (90.0, 90.0, 120.0, 120.0), 0.25) == (90.0, 90.0, 120.0, 120.0)
    # Far away: snap.
    assert ease_toward(cur, (400.0, 400.0, 100.0, 100.0), 0.25) == (400.0, 400.0, 100.0, 100.0)


def test_jittery_detections_do_not_move_block_back_and_forth(page):
    t = RegionTracker(overlay_in_capture=False, padding=0)
    f = view(page, 0)
    t.add_detections([DET], f, gray(f), 0.0, gray(f), now=0.0)
    lefts = []
    for i, dx in enumerate([6, -6, 6, -6, 6, -6], start=1):
        d = Detection(DET.label, 0.9, DET.x + dx, DET.y, DET.w, DET.h)
        t.add_detections([d], f, gray(f), i * 0.1, gray(f), now=i * 0.1)
        lefts.append(t.regions[0].rect[0])
    # After the first swing the block settles over both positions: its edge wobbles by
    # a quarter of the jitter instead of following each 12 px swing.
    assert max(lefts[1:]) - min(lefts[1:]) <= 3
    x, _, w, _ = t.regions[0].rect
    assert x <= DET.x - 6 + 6 and x + w >= DET.x + DET.w   # still covers the content
