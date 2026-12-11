import cv2
import numpy as np
import pytest

from beta_blocker.brand_render import BRAND_KINDS, CONTENT_KINDS, render
from beta_blocker.config import Style
from beta_blocker.proxy.render import render_region


@pytest.fixture
def face_like():
    """A structured picture: smooth gradient with sharp features, like a face crop."""
    rng = np.random.default_rng(4)
    img = cv2.GaussianBlur(rng.integers(0, 256, (220, 200, 3), dtype=np.uint8), (0, 0), 6)
    cv2.circle(img, (70, 80), 14, (20, 20, 20), -1)
    cv2.circle(img, (130, 80), 14, (20, 20, 20), -1)
    cv2.ellipse(img, (100, 160), (40, 12), 0, 0, 180, (30, 30, 120), 4)
    return img


@pytest.mark.parametrize("kind", BRAND_KINDS)
def test_every_style_keeps_size(face_like, kind):
    out = render(face_like, kind)
    assert out.shape == face_like.shape and out.dtype == np.uint8


@pytest.mark.parametrize("kind", CONTENT_KINDS)
def test_content_styles_destroy_detail(face_like, kind):
    """The censored version must not correlate with the fine structure of the original."""
    out = render(face_like, kind)
    edges = lambda im: cv2.Laplacian(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), cv2.CV_32F)
    a, b = edges(face_like).ravel(), edges(out).ravel()
    corr = float(np.corrcoef(a, b)[0, 1])
    assert abs(corr) < 0.3, f"{kind}: edge correlation {corr:.2f}"


def test_glitch_changes_over_time(face_like):
    assert not np.array_equal(render(face_like, "glitch", t=0.0), render(face_like, "glitch", t=0.5))


def test_redact_and_stamp_use_brand_colors(face_like):
    redact = render(face_like, "redact", color="#07070a", color2="#ff2e93")
    assert tuple(redact[110, 100]) == (10, 7, 7)            # black body
    assert tuple(redact[0, 100]) == (147, 46, 255)          # pink border
    stamp = render(face_like, "stamp", color="#07070a", color2="#ff2e93")
    assert tuple(stamp[2, 2]) == (147, 46, 255)             # pink background


def test_proxy_renders_brand_styles(face_like):
    out = render_region(face_like, Style(kind="redact"))
    assert tuple(out[110, 100]) == (10, 7, 7)
