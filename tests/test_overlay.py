from beta_blocker.overlay import to_logical


def test_to_logical_identity():
    (r,) = to_logical([(10, 20, 30, 40)], 1.0)
    assert (r.x(), r.y(), r.width(), r.height()) == (10, 20, 30, 40)


def test_to_logical_rounds_outward_on_hidpi():
    (r,) = to_logical([(11, 21, 31, 41)], 2.0)
    # Physical 11..42 x 21..62 -> logical 5..21 x 10..31: never smaller than the region.
    assert (r.x(), r.y(), r.right() + 1, r.bottom() + 1) == (5, 10, 21, 31)
