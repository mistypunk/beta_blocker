"""Linux: redirect the machine's web traffic to the proxy while the app runs.

A root-owned helper (installed once by `scripts/transparent.sh install`, allowed through sudoers
without a password for this single purpose) loads/removes an nftables table. The helper also starts
a watchdog that removes the rules when this process dies, so a crash never leaves the web broken.

The proxy must run in the exempt group, or its own upstream connections would be redirected back
into itself; `reexec_in_group` takes care of that.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys

log = logging.getLogger(__name__)

HELPER = "/usr/local/lib/beta-blocker/fw-helper"
GROUP = "beta-blocker"


def available() -> bool:
    return sys.platform.startswith("linux") and os.access(HELPER, os.X_OK)


def _helper(*args: str) -> bool:
    r = subprocess.run(["sudo", "-n", HELPER, *args], capture_output=True, text=True)
    if r.returncode != 0:
        log.error("firewall helper %s failed: %s", args[0], (r.stderr or r.stdout).strip())
    return r.returncode == 0


def enable() -> bool:
    """Start redirecting. Call once the proxy listens."""
    return _helper("up", str(os.getpid()))


def disable() -> bool:
    return _helper("down")


class Redirect:
    """The on/off state of the redirect. `allowed` is False when it is not available/wanted, in
    which case switching is a no-op (the proxy then only serves apps configured to use it)."""

    def __init__(self, allowed: bool):
        self.allowed = allowed
        self.active = False

    def set(self, on: bool) -> bool:
        """Returns False if the switch could not be made."""
        if not self.allowed or on == self.active:
            return True
        ok = enable() if on else disable()
        if ok:
            self.active = on
        return ok

    def close(self) -> None:
        if self.allowed:
            disable()
            self.active = False


def group_gid() -> int | None:
    try:
        import grp
        return grp.getgrnam(GROUP).gr_gid
    except (ImportError, KeyError):
        return None


def in_group() -> bool:
    gid = group_gid()
    return gid is not None and os.getegid() == gid


def reexec_in_group(argv: list[str]) -> None:
    """Replace this process by itself running with primary group `GROUP` (no password needed for
    members; `newgrp` reads the command from stdin). Returns only if that is impossible."""
    if os.environ.get("BB_REEXEC") or group_gid() is None:
        return
    cmd = [sys.executable, *argv] if getattr(sys, "frozen", False) else \
        [sys.executable, "-m", "beta_blocker.proxy_app", *argv]
    os.environ["BB_REEXEC"] = "1"
    os.environ["BB_ARGV_JSON"] = json.dumps(cmd)
    script = b"exec python3 -c 'import json,os; a=json.loads(os.environ[\"BB_ARGV_JSON\"]); os.execvp(a[0], a)'\n"
    r, w = os.pipe()
    os.write(w, script)
    os.close(w)
    os.dup2(r, 0)
    try:
        os.execvp("newgrp", ["newgrp", GROUP])
    except OSError:
        log.warning("could not switch to group %s", GROUP)
