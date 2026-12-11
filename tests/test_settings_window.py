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


def test_proxy_switch_in_window_and_tray_sync(qapp):
    from beta_blocker.tray import Tray

    win = SettingsWindow(Settings(), None, quit_on_close=False)
    seen = []
    win.settings_changed.connect(seen.append)
    win.set_enabled(False)
    assert seen[-1].proxy_enabled is False and "off" in win._status.text()
    win.set_enabled(True)
    assert seen[-1].proxy_enabled is True


def test_redirect_switch_logic(monkeypatch):
    from beta_blocker.proxy import firewall

    calls = []
    monkeypatch.setattr(firewall, "enable", lambda: calls.append("up") or True)
    monkeypatch.setattr(firewall, "disable", lambda: calls.append("down") or True)
    sw = firewall.Redirect(True)
    assert sw.set(True) and sw.set(True) and sw.set(False) and sw.set(False)
    assert calls == ["up", "down"]
    monkeypatch.setattr(firewall, "enable", lambda: False)
    assert sw.set(True) is False and sw.active is False
    off = firewall.Redirect(False)
    assert off.set(True) and calls == ["up", "down"]


def test_disabled_proxy_does_not_censor():
    from beta_blocker.proxy.media import MediaCensor

    mc = MediaCensor(object(), Settings(proxy_enabled=False))
    assert not mc.active()
    mc.apply_settings(Settings(proxy_enabled=True, paused=True))
    assert not mc.active()
    mc.apply_settings(Settings())
    assert mc.active()


def test_status_pill_follows_state(qapp):
    win, _ = make(qapp)
    assert win._pill.text() == "ARMED"
    win.set_paused(True)
    assert win._pill.text() == "PAUSED"
    win.set_paused(False)
    win._set_classes(frozenset())
    assert win._pill.text() == "IDLE"


def test_screen_switch_in_window(qapp):
    win = SettingsWindow(Settings(), None, quit_on_close=False)
    seen = []
    win.settings_changed.connect(seen.append)
    assert Settings().screen_enabled is False
    win.set_screen(True)
    assert seen[-1].screen_enabled is True
    win.set_enabled(False)
    assert "screen only" in win._status.text()
    win.set_screen(False)
    assert "Everything is off" in win._status.text()
