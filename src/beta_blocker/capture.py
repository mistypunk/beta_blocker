"""Screen capture via mss."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import mss
import numpy as np


@dataclass(frozen=True)
class Monitor:
    index: int  # 1-based, matching mss.monitors
    left: int
    top: int
    width: int
    height: int
    name: str = ""
    output: str = ""  # connector name on Linux (e.g. "DP-0"), matches QScreen.name()

    def as_mss(self) -> dict:
        return {"left": self.left, "top": self.top, "width": self.width, "height": self.height}


def list_monitors() -> list[Monitor]:
    with mss.MSS() as sct:
        return [
            Monitor(i, m["left"], m["top"], m["width"], m["height"], m.get("name", ""), m.get("output", ""))
            for i, m in enumerate(sct.monitors)
            if i > 0  # index 0 is the union of all monitors
        ]


class ScreenGrabber:
    """Grabs monitor frames as BGR arrays. Create and use it on a single thread."""

    def __init__(self):
        self._sct = mss.MSS()

    def grab(self, monitor: Monitor) -> np.ndarray:
        shot = self._sct.grab(monitor.as_mss())
        bgra = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)
        return cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR)

    def close(self) -> None:
        self._sct.close()
