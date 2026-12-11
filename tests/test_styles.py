import numpy as np
import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPainter

from beta_blocker.config import SHAPES, STYLE_KINDS, Style
from beta_blocker.styles import make_patch, paint_region, shape_region


@pytest.fixture
def snapshot():
    return np.random.default_rng(0).integers(0, 256, (120, 90, 3), dtype=np.uint8)


def test_mosaic_keeps_one_color_per_cell(snapshot):
    patch = make_patch(snapshot, Style(kind="mosaic", block_size=18))
    arr = np.frombuffer(patch.constBits(), np.uint8, patch.sizeInBytes()).reshape(120, patch.bytesPerLine())
    colors = {tuple(px) for px in arr[:, : 90 * 3].reshape(-1, 3)}
    assert len(colors) < 100            # noise had ~10k distinct colors


@pytest.mark.parametrize("kind", ["scanline"])
def test_patch_hides_detail(snapshot, kind):
    """Smoothing styles. Glitch and ASCII add edges on purpose; their privacy is checked
    by edge correlation in test_brand_render."""
    patch = make_patch(snapshot, Style(kind=kind, block_size=18))
    assert (patch.width(), patch.height()) == (90, 120)
    ptr = patch.constBits()
    arr = np.frombuffer(ptr, np.uint8, patch.sizeInBytes()).reshape(120, patch.bytesPerLine())[:, : 90 * 3]
    # Neighboring pixels become much more similar than in random noise.
    assert np.abs(np.diff(arr.astype(int), axis=1)).mean() < np.abs(np.diff(snapshot.astype(int), axis=1)).mean() / 3


def test_no_patch_for_flat_styles(snapshot):
    assert make_patch(snapshot, Style(kind="redact")) is None
    assert make_patch(snapshot, Style(kind="stamp")) is None
    assert make_patch(None, Style(kind="mosaic")) is None


@pytest.mark.parametrize("kind", STYLE_KINDS)
@pytest.mark.parametrize("shape", SHAPES)
def test_every_style_paints_inside_its_shape(qapp, snapshot, kind, shape):
    style = Style(kind=kind, shape=shape, color="#ff0000", color2="#00ff00")
    img = QImage(200, 200, QImage.Format.Format_RGB32)
    img.fill(0xFFFFFFFF)
    area = QRect(50, 40, 90, 120)
    p = QPainter(img)
    p.setClipRegion(shape_region(area, shape))
    paint_region(p, area, style, make_patch(snapshot, style))
    p.end()
    assert img.pixel(5, 5) == 0xFFFFFFFF            # outside untouched
    assert img.pixel(95, 100) != 0xFFFFFFFF         # center painted
