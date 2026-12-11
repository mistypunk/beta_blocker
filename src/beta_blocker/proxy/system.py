"""Pointing the OS (and trusting our CA) so applications send their traffic through the proxy."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)


class SystemProxy:
    """Sets the OS-wide proxy while active and restores the previous value on `disable()`.

    Supported: Windows (WinINet registry, used by Chrome/Edge/Discord/most apps) and GNOME
    (gsettings). Elsewhere `enable()` returns False and the user must set the proxy by hand.
    """

    def __init__(self, host: str, port: int):
        self.host, self.port = host, port
        self._restore = None

    def enable(self) -> bool:
        if sys.platform == "win32":
            return self._enable_windows()
        if shutil.which("gsettings"):
            return self._enable_gnome()
        return False

    def disable(self) -> None:
        restore, self._restore = self._restore, None
        if restore is not None:
            try:
                restore()
            except Exception:
                log.exception("could not restore the system proxy")

    # ------------------------------------------------------------------ Windows

    def _enable_windows(self) -> bool:
        import ctypes
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"

        def read(key, name, default):
            try:
                return winreg.QueryValueEx(key, name)[0]
            except FileNotFoundError:
                return default

        def refresh():
            wininet = ctypes.windll.wininet
            wininet.InternetSetOptionW(0, 39, 0, 0)  # SETTINGS_CHANGED
            wininet.InternetSetOptionW(0, 37, 0, 0)  # REFRESH

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS) as key:
            old = (read(key, "ProxyEnable", 0), read(key, "ProxyServer", ""), read(key, "ProxyOverride", ""))
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, f"{self.host}:{self.port}")
            winreg.SetValueEx(key, "ProxyOverride", 0, winreg.REG_SZ, "<local>")
        refresh()

        def restore():
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS) as key:
                winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, old[0])
                winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, old[1])
                winreg.SetValueEx(key, "ProxyOverride", 0, winreg.REG_SZ, old[2])
            refresh()

        self._restore = restore
        return True

    # ------------------------------------------------------------------ GNOME

    def _enable_gnome(self) -> bool:
        def gs(*args: str) -> str:
            r = subprocess.run(["gsettings", *args], capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(r.stderr.strip())
            return r.stdout.strip()

        try:
            old_mode = gs("get", "org.gnome.system.proxy", "mode")
            old = {s: (gs("get", f"org.gnome.system.proxy.{s}", "host"),
                       gs("get", f"org.gnome.system.proxy.{s}", "port")) for s in ("http", "https")}
            for s in ("http", "https"):
                gs("set", f"org.gnome.system.proxy.{s}", "host", self.host)
                gs("set", f"org.gnome.system.proxy.{s}", "port", str(self.port))
            gs("set", "org.gnome.system.proxy", "mode", "manual")
        except (RuntimeError, OSError):
            log.warning("gsettings is not usable here; set the proxy manually", exc_info=True)
            return False

        def restore():
            for s, (host, port) in old.items():
                gs("set", f"org.gnome.system.proxy.{s}", "host", host.strip("'"))
                gs("set", f"org.gnome.system.proxy.{s}", "port", port)
            gs("set", "org.gnome.system.proxy", "mode", old_mode.strip("'"))

        self._restore = restore
        return True


def install_ca(cert: Path) -> list[str]:
    """Trust the CA for the current user where that can be automated. Returns what was done/needed."""
    notes: list[str] = []
    if sys.platform == "win32":
        r = subprocess.run(["certutil", "-user", "-addstore", "Root", str(cert)], capture_output=True, text=True)
        notes.append("Windows: certificate added to your user Root store (confirm the security prompt)."
                     if r.returncode == 0 else f"Windows: certutil failed: {r.stdout.strip()[-200:]}")
        notes.append("Firefox keeps its own store: import the file via Settings > Certificates > Import.")
        return notes
    nssdb = Path.home() / ".pki" / "nssdb"
    if shutil.which("certutil") and nssdb.exists():  # Chrome/Chromium/Electron on Linux
        r = subprocess.run(["certutil", "-d", f"sql:{nssdb}", "-A", "-t", "C,,", "-n", "beta-blocker",
                            "-i", str(cert)], capture_output=True, text=True)
        notes.append("Chromium-based apps: certificate added to ~/.pki/nssdb." if r.returncode == 0
                     else f"certutil failed: {r.stderr.strip()[-200:]}")
    else:
        notes.append("Chromium-based apps: install 'nss' (certutil) and re-run, or import the file in "
                     "chrome://settings/certificates > Authorities.")
    notes.append("Firefox: Settings > Privacy & Security > Certificates > View > Authorities > Import.")
    notes.append(f"System-wide (e.g. Arch): sudo trust anchor --store {cert}")
    return notes
