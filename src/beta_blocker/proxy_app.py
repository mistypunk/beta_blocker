"""Proxy mode entry point: pictures and videos are censored in transit, not on screen.

Applications are pointed at a local intercepting proxy (system-wide or per app). Every image
and video response is analyzed and rewritten before the application receives it.
"""

from __future__ import annotations

import argparse
import copy
import logging
import signal
import sys
import threading

from censor_core import CensorEngine

from . import __version__
from .config import Settings, config_path, load_settings, save_settings
from .proxy import firewall
from .proxy.media import MediaCensor
from .proxy.notify import Notifier
from .proxy.server import ProxyServer, ca_cert_path
from .proxy.system import SystemProxy, install_ca

log = logging.getLogger("beta_blocker")

# The engine reports everything above this score; the user's sensitivity filters further.
ENGINE_MIN_SCORE = 0.15

def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="beta-blocker",
                                description="Local proxy that censors nudity in images and videos.")
    p.add_argument("--port", type=int, help="proxy port (saved in the settings)")
    p.add_argument("--headless", action="store_true", help="run only the proxy, without the tray/UI")
    p.add_argument("--system-proxy", action="store_true",
                   help="also set the OS proxy while running (Windows, GNOME); restored on exit")
    p.add_argument("--no-redirect", action="store_true",
                   help="do not redirect the machine's web traffic to the proxy (Linux; the redirect is "
                        "on by default once `scripts/transparent.sh install` was run)")
    p.add_argument("--no-notify", action="store_true", help="no desktop notification when something is censored")
    p.add_argument("--install-ca", action="store_true", help="trust the proxy CA for this user and exit")
    p.add_argument("--print-ca", action="store_true", help="print the CA certificate path and exit")
    p.add_argument("--settings", action="store_true", help="open the settings window on start")
    p.add_argument("--debug", action="store_true", help="verbose logging")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p.parse_args(argv)


def ensure_ca(settings: Settings, port: int) -> None:
    """Generating the CA is a side effect of starting the proxy once."""
    if ca_cert_path().exists():
        return
    censor = MediaCensor(_NoEngine(), settings)
    server = ProxyServer(censor, port)
    server.start()
    server.stop()


class _NoEngine:
    def detect(self, *a, **kw):
        return []


def start_proxy(settings: Settings, transparent: bool = False, notify: bool = False) -> tuple[ProxyServer, MediaCensor]:
    engine = CensorEngine(score_threshold=ENGINE_MIN_SCORE, classes=None)
    censor = MediaCensor(engine, settings)
    notifier = Notifier() if notify else None
    server = ProxyServer(censor, settings.proxy_port, ignore_hosts=settings.ignore_hosts,
                         transparent_port=settings.transparent_port if transparent else None,
                         on_censored=notifier.censored if notifier else None,
                         on_notice=notifier.notice if notifier else None)
    server.start()
    return server, censor


def describe(settings: Settings, redirect: bool = False) -> str:
    if redirect:
        return f"Running in the background: all web traffic goes through the proxy. CA: {ca_cert_path()}"
    return (f"Proxy 127.0.0.1:{settings.proxy_port} · CA: {ca_cert_path()}\n"
            "Point your apps at this HTTP/HTTPS proxy and trust the CA (see --install-ca).")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings, existed = load_settings()
    if args.port:
        settings.proxy_port = args.port

    if args.print_ca or args.install_ca:
        ensure_ca(settings, settings.proxy_port)
        print(ca_cert_path())
        if args.install_ca:
            print("\n".join(install_ca(ca_cert_path())))
        return 0

    log.info("settings: %s", config_path())
    redirect = firewall.available() and not args.no_redirect
    if redirect and not firewall.in_group():
        firewall.reexec_in_group(sys.argv[1:] if argv is None else argv)
        if not firewall.in_group():
            log.error("cannot run in group %r; starting without the redirect", firewall.GROUP)
            redirect = False
    try:
        server, censor = start_proxy(settings, redirect, notify=not args.no_notify)
    except RuntimeError as exc:
        log.error("%s (is port %d in use? try --port)", exc, settings.proxy_port)
        return 1
    if not existed or args.port:
        save_settings(settings)

    switch = firewall.Redirect(redirect)
    if not switch.set(settings.proxy_enabled):
        log.error("could not enable the redirect; the proxy only serves apps configured to use it")
        switch.allowed = False
    sysproxy = SystemProxy("127.0.0.1", settings.proxy_port)
    if args.system_proxy and not sysproxy.enable():
        log.warning("cannot set the system proxy on this platform; configure it manually")

    def shutdown() -> None:
        switch.close()  # first: nothing may be sent to a proxy that is going away
        sysproxy.disable()
        server.stop()

    try:
        if args.headless:
            print(describe(settings))
            stop = threading.Event()
            signal.signal(signal.SIGINT, lambda *_: stop.set())
            signal.signal(signal.SIGTERM, lambda *_: stop.set())
            while not stop.wait(0.5):
                if server.died.is_set():
                    log.error("the proxy stopped unexpectedly; shutting down")
                    return 1
            return 0
        return run_ui(settings, censor, args, switch, server)
    finally:
        shutdown()


def run_ui(settings: Settings, censor: MediaCensor, args: argparse.Namespace,
           switch: firewall.Redirect | None = None,
           server: ProxyServer | None = None) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from .screen import ScreenCensor
    from .settings_window import SettingsWindow
    from .tray import app_icon, make_tray

    qt_app = QApplication(sys.argv[:1])
    qt_app.setApplicationName("Beta Blocker")
    qt_app.setQuitOnLastWindowClosed(False)
    qt_app.setWindowIcon(app_icon())

    state = {"settings": settings}
    save_timer = QTimer()
    save_timer.setSingleShot(True)
    save_timer.setInterval(500)
    save_timer.timeout.connect(lambda: save_settings(state["settings"]))

    tray_holder: dict = {}
    window = SettingsWindow(settings, None, quit_on_close=False, info=describe(settings, bool(switch and switch.allowed)))
    window.setWindowIcon(app_icon())

    screen = ScreenCensor(qt_app, censor.engine)

    def sync_controls() -> None:
        cur = state["settings"]
        window.set_enabled(cur.proxy_enabled)
        window.set_screen(cur.screen_enabled)
        tray = tray_holder.get("tray")
        if tray is not None:
            tray.update_toggle("proxy", cur.proxy_enabled)
            tray.update_toggle("screen", cur.screen_enabled)

    def apply(new: Settings) -> None:
        old = state["settings"]
        failed = False
        if new.proxy_enabled != old.proxy_enabled and switch is not None and not switch.set(new.proxy_enabled):
            new.proxy_enabled, failed = old.proxy_enabled, True  # the firewall refused: keep the old state
        if new.screen_enabled != old.screen_enabled:
            if new.screen_enabled:
                if not screen.start(new):
                    log.error("could not start screen censoring (no usable monitor?)")
                    new.screen_enabled, failed = False, True
            else:
                screen.stop()
        elif screen.running:
            screen.apply(new)
        state["settings"] = new
        censor.apply_settings(new)
        tray = tray_holder.get("tray")
        if tray is not None:
            tray.update_paused(new.paused)
        if failed:
            QTimer.singleShot(0, sync_controls)
        else:
            sync_controls()
        save_timer.start()

    window.settings_changed.connect(apply)
    window.quit_requested.connect(qt_app.quit)

    tray = make_tray(qt_app, window, settings.paused, window.set_paused, [
        ("proxy", "Proxy on", settings.proxy_enabled, window.set_enabled),
        ("screen", "Screen censoring", settings.screen_enabled, window.set_screen),
    ])
    if tray is not None:
        tray_holder["tray"] = tray
    else:
        window._quit_on_close = True

    if settings.screen_enabled and not screen.start(settings):
        log.error("could not start screen censoring (no usable monitor?)")
        state["settings"].screen_enabled = False
        sync_controls()
    qt_app.aboutToQuit.connect(screen.stop)

    def flush() -> None:
        if save_timer.isActive():
            save_timer.stop()
            save_settings(state["settings"])

    qt_app.aboutToQuit.connect(flush)
    if args.settings or tray is None:
        window.show()

    signal.signal(signal.SIGINT, lambda *_: qt_app.quit())
    signal.signal(signal.SIGTERM, lambda *_: qt_app.quit())
    heartbeat = QTimer()
    def check_proxy() -> None:
        if server is not None and server.died.is_set():
            log.error("the proxy stopped unexpectedly; quitting")
            qt_app.quit()

    heartbeat.timeout.connect(check_proxy)
    heartbeat.start(200)
    return qt_app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
