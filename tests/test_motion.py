import cv2
import numpy as np
import pytest

from beta_blocker.motion import estimate_motion


@pytest.fixture(scope="module")
def page():
    """A text-like page: rows of dark word blocks on a light background, plus a photo."""
    rng = np.random.default_rng(1)
    img = np.full((2400, 1600), 236, np.uint8)
    for y in range(40, 2400, 28):
        x = 60
        while x < 1500:
            w = int(rng.integers(20, 90))
            cv2.rectangle(img, (x, y), (x + w, y + 10), 60, -1)
            x += w + 14
    img[300:700, 500:900] = cv2.GaussianBlur(rng.integers(0, 256, (400, 400), dtype=np.uint8), (0, 0), 3)
    return img


RECT = (640.0, 420.0, 120.0, 150.0)


@pytest.mark.parametrize("shift", [0, 7, 40, 110])
def test_follows_vertical_scroll_with_covered_center(page, shift):
    prev = page[200:1280].copy()
    curr = page[200 + shift : 1280 + shift].copy()
    x, y, w, h = map(int, RECT)
    prev[y : y + h, x : x + w] = 0   # our overlay in both captures, at the old position
    curr[y : y + h, x : x + w] = 0
    m = estimate_motion(prev, curr, RECT, covered=RECT, guess=(0, -shift * 0.8))
    assert m is not None
    # Within the coarse stage's 4 px quantum even when the fine stage cannot refine
    # (large jumps where most context lands under the stale overlay).
    assert m.dx == pytest.approx(0, abs=4)
    assert m.dy == pytest.approx(-shift, abs=4)


def test_repetitive_text_does_not_alias(page):
    """Lines repeat every 28 px; a 40 px scroll must not be read as -12 px."""
    prev = page[200:1280].copy()
    curr = page[240:1320].copy()
    m = estimate_motion(prev, curr, (300.0, 900.0, 100.0, 80.0))
    assert m.dy == pytest.approx(-40, abs=1.0)


def test_follows_diagonal_move_without_cover(page):
    prev = page[200:1280, 100:1400].copy()
    curr = page[215:1295, 125:1425].copy()
    m = estimate_motion(prev, curr, RECT)
    assert (m.dx, m.dy) == (pytest.approx(-25, abs=1.0), pytest.approx(-15, abs=1.0))


def test_scene_cut_is_untrustworthy(page):
    prev = page[200:1280].copy()
    curr = np.random.default_rng(5).integers(0, 256, prev.shape, dtype=np.uint8)
    assert estimate_motion(prev, curr, RECT) is None


def test_flat_area_has_no_estimate():
    flat = np.full((600, 800), 128, np.uint8)
    assert estimate_motion(flat, flat, (300, 200, 100, 100)) is None
