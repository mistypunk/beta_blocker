"""User settings, their on-disk JSON format, and display metadata for the UI."""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from censor_core import DEFAULT_CENSOR_CLASSES, LABELS

log = logging.getLogger(__name__)

STYLE_KINDS = ("redact", "mosaic", "scanline", "glitch", "ascii", "stamp")
SHAPES = ("rect", "rounded", "ellipse")
LEGACY_STYLE_KINDS = {"solid": "redact", "pixelate": "mosaic", "blur": "scanline",
                      "stripes": "redact", "sticker": "stamp"}
"""Styles from before the brand redesign, mapped to their closest replacement on load."""

# (group title, [(label, display name), ...]) in UI order. Covers every model label.
CLASS_GROUPS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Explicit", [
        ("FEMALE_GENITALIA_EXPOSED", "Female genitalia"),
        ("MALE_GENITALIA_EXPOSED", "Male genitalia"),
        ("FEMALE_BREAST_EXPOSED", "Female breasts"),
        ("BUTTOCKS_EXPOSED", "Buttocks"),
        ("ANUS_EXPOSED", "Anus"),
    ]),
    ("Other exposed skin", [
        ("MALE_BREAST_EXPOSED", "Male chest"),
        ("BELLY_EXPOSED", "Belly"),
        ("ARMPITS_EXPOSED", "Armpits"),
        ("FEET_EXPOSED", "Feet"),
    ]),
    ("Covered (clothed)", [
        ("FEMALE_GENITALIA_COVERED", "Female genitalia"),
        ("FEMALE_BREAST_COVERED", "Female breasts"),
        ("BUTTOCKS_COVERED", "Buttocks"),
        ("ANUS_COVERED", "Anus"),
        ("BELLY_COVERED", "Belly"),
        ("ARMPITS_COVERED", "Armpits"),
        ("FEET_COVERED", "Feet"),
    ]),
    ("Faces", [
        ("FACE_FEMALE", "Female face"),
        ("FACE_MALE", "Male face"),
    ]),
]
assert sorted(label for _, items in CLASS_GROUPS for label, _ in items) == sorted(LABELS)

EXPOSED_CLASSES = frozenset(label for label in LABELS if label.endswith("_EXPOSED"))


@dataclass
class Style:
    kind: str = "redact"
    shape: str = "rect"
    color: str = "#07070a"
    """Base color: the block fill (redact) and the ink on the stamp."""
    color2: str = "#ff2e93"
    """Accent color: borders, tint, the stamp background."""
    block_size: int = 18
    """Strength: mosaic cell size, blur amount, glitch intensity, ASCII cell size."""
    sticker: str = "BLOCKED"
    """Text under the β on the stamp style."""


@dataclass
class Settings:
    classes: frozenset[str] = field(default_factory=lambda: DEFAULT_CENSOR_CLASSES)
    style: Style = field(default_factory=Style)

    fps: float = 6.0
    """Maximum detector passes per second, per monitor."""
    score_threshold: float = 0.3
    padding: float = 0.15
    """Extra margin around each detection, as a fraction of its size."""
    monitors: list[int] | None = None
    """1-based monitor indices to protect. None protects every monitor."""
    paused: bool = False

    track_fps: float = 30.0
    """Capture + optical-flow tracking rate while something is covered."""
    tile_size: int | None = 720

    # --- proxy mode (media is censored in transit instead of on screen) ---
    proxy_port: int = 8899
    screen_enabled: bool = False
    """Also censor the screen itself (overlay), independent of the proxy. Opt-in."""
    proxy_enabled: bool = True
    """Proxy mode master switch. Off: the redirect is removed and nothing is inspected."""
    transparent_port: int = 8898
    """Port for firewall-redirected traffic (`--transparent`)."""
    fail_open: bool = False
    """If a picture or video cannot be analyzed: True lets the original through, False blocks it."""
    censor_video: bool = True
    max_video_mb: int = 200
    """Videos larger than this are not analyzed (handled according to `fail_open`)."""
    min_image_px: int = 96
    """Images with a side shorter than this (icons, sprites) are passed through untouched."""
    ignore_hosts: list[str] = field(default_factory=list)
    """Regexes of hosts the proxy must not intercept (apps that pin certificates, banks...)."""

    def to_json(self) -> dict:
        data = asdict(self)
        data["classes"] = sorted(self.classes)
        return data

    @classmethod
    def from_json(cls, data: dict) -> "Settings":
        """Build settings from JSON, ignoring unknown keys and invalid values."""
        s = cls()
        known = {f.name for f in fields(cls)}
        for key, value in data.items():
            if key not in known or key in ("classes", "style"):
                continue
            setattr(s, key, value)
        if isinstance(data.get("classes"), list):
            s.classes = frozenset(c for c in data["classes"] if c in LABELS)
        if isinstance(data.get("style"), dict):
            style_keys = {f.name for f in fields(Style)}
            s.style = Style(**{k: v for k, v in data["style"].items() if k in style_keys})
        s.style.kind = LEGACY_STYLE_KINDS.get(s.style.kind, s.style.kind)
        if s.style.kind not in STYLE_KINDS:
            s.style.kind = Style.kind
        if s.style.shape not in SHAPES:
            s.style.shape = Style.shape
        return s


def config_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "beta-blocker" / "config.json"


def load_settings(path: Path | None = None) -> tuple[Settings, bool]:
    """Returns (settings, existed). Falls back to defaults on a missing or broken file."""
    path = path or config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Settings(), False
    except (OSError, ValueError):
        log.warning("could not read %s; using defaults", path, exc_info=True)
        return Settings(), True
    try:
        return Settings.from_json(data), True
    except (TypeError, ValueError):
        log.warning("invalid settings in %s; using defaults", path, exc_info=True)
        return Settings(), True


def save_settings(settings: Settings, path: Path | None = None) -> None:
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings.to_json(), indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
