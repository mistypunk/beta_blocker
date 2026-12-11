import json

from censor_core import DEFAULT_CENSOR_CLASSES

from beta_blocker.config import Settings, Style, load_settings, save_settings


def test_roundtrip(tmp_path):
    path = tmp_path / "config.json"
    s = Settings(classes=frozenset({"FEET_EXPOSED"}), style=Style(kind="glitch", sticker="NOPE"), fps=7)
    save_settings(s, path)
    loaded, existed = load_settings(path)
    assert existed
    assert loaded == s


def test_missing_file_gives_defaults(tmp_path):
    s, existed = load_settings(tmp_path / "nope.json")
    assert not existed and s.classes == DEFAULT_CENSOR_CLASSES


def test_broken_file_gives_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{not json")
    s, existed = load_settings(path)
    assert existed and s == Settings()


def test_unknown_and_invalid_values_are_ignored(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "classes": ["FEET_EXPOSED", "NOT_A_LABEL"],
        "style": {"kind": "laser", "shape": "ellipse", "bogus": 1},
        "from_the_future": True,
    }))
    s, _ = load_settings(path)
    assert s.classes == frozenset({"FEET_EXPOSED"})
    assert s.style.kind == Style.kind and s.style.shape == "ellipse"


def test_proxy_settings_roundtrip():
    from beta_blocker.config import Settings

    s = Settings.from_json({"proxy_port": 9000, "fail_open": True, "ignore_hosts": ["bank\\.com"]})
    again = Settings.from_json(s.to_json())
    assert (again.proxy_port, again.fail_open, again.ignore_hosts) == (9000, True, ["bank\\.com"])
    assert Settings().censor_video is True


def test_pre_redesign_styles_are_migrated(tmp_path):
    path = tmp_path / "config.json"
    for old, new in (("pixelate", "mosaic"), ("blur", "scanline"), ("sticker", "stamp"), ("solid", "redact")):
        path.write_text(json.dumps({"style": {"kind": old}}))
        s, _ = load_settings(path)
        assert s.style.kind == new
