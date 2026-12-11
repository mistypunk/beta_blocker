"""Platform-specific window tweaks."""

from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)

_WDA_EXCLUDEFROMCAPTURE = 0x00000011


def exclude_from_capture(window_id: int) -> bool:
    """Hide a window from screen capture. Returns True if the platform honored it.

    Only Windows 10 2004+ supports this. Elsewhere the overlay will appear in our own
    captures, and the tracker switches to its ring-based strategy.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ok = bool(ctypes.windll.user32.SetWindowDisplayAffinity(window_id, _WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        log.exception("SetWindowDisplayAffinity failed")
        return False
    if not ok:
        log.warning("SetWindowDisplayAffinity was rejected; Windows 10 2004 or newer is required")
    return ok
