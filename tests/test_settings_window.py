from beta_blocker.capture import Monitor
from beta_blocker.config import EXPOSED_CLASSES, Settings
from beta_blocker.settings_window import SettingsWindow, sensitivity_to_threshold, threshold_to_sensitivity

MONITORS = [Monitor(1, 0, 0, 1920, 1080, "A"), Monitor(2, 1920, 0, 2560, 1080, "B")]


def make(qapp):
    win = SettingsWindow(Settings(), MONITORS, quit_on_close=False)
    seen = []
    win.settings_changed.connect(seen.append)
    return win, seen


def test_sensitivity_mapping_roundtrips():
    for t in (0.15, 0.3, 0.55):
        assert abs(sensitivity_to_threshold(threshold_to_sensitivity(t)) - t) < 0.005


def test_preset_and_checkbox_edit_classes(qapp):
    win, seen = make(qapp)
    win._set_classes(EXPOSED_CLASSES)
    assert seen[-1].classes == EXPOSED_CLASSES
    win._class_boxes["FEET_EXPOSED"].setChecked(False)
    assert "FEET_EXPOSED" not in seen[-1].classes


def test_style_changes_emit(qapp):
    win, seen = make(qapp)
    win._kind.setCurrentIndex(win._kind.findData("stamp"))
    win._sticker.setCurrentText("NOPE")
    assert seen[-1].style.kind == "stamp" and seen[-1].style.sticker == "NOPE"


def test_monitor_selection(qapp):
    win, seen = make(qapp)
    win._monitor_boxes[2].setChecked(False)
    assert seen[-1].monitors == [1]
    win._monitor_boxes[2].setChecked(True)
    assert seen[-1].monitors is None


def test_pause(qapp):
    win, seen = make(qapp)
    win.set_paused(True)
    assert seen[-1].paused and win._pause.text() == "Resume"


def test_proxy_mode_has_proxy_options_and_no_monitors(qapp):
    win = SettingsWindow(Settings(), None, quit_on_close=False, info="Proxy 127.0.0.1:8899")
    seen = []
    win.settings_changed.connect(seen.append)
    assert not win._monitor_boxes
    win._fail_open.setChecked(True)
    win._video.setChecked(False)
    assert seen[-1].fail_open is True and seen[-1].censor_video is False
    assert seen[-1].monitors is None


def test_status_pill_follows_state(qapp):
    win, _ = make(qapp)
    assert win._pill.text() == "ARMED"
    win.set_paused(True)
    assert win._pill.text() == "PAUSED"
    win.set_paused(False)
    win._set_classes(frozenset())
    assert win._pill.text() == "IDLE"
