"""Censoring of whole pictures and videos (bytes in, bytes out), independent of the proxy."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np

from censor_core import CensorEngine, Detection

from ..config import Settings
from .render import censor_image

log = logging.getLogger(__name__)

IMAGE_TYPES = {"image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png", "image/webp": ".webp",
               "image/bmp": ".bmp"}
VIDEO_TYPES = {"video/mp4", "video/webm", "video/quicktime", "video/x-matroska", "video/mp2t",
               "video/x-m4v", "video/ogg", "image/gif"}
GENERIC_TYPES = {"application/octet-stream", "binary/octet-stream", ""}


class MediaError(Exception):
    """The media could not be analyzed (corrupt, unsupported, too large...)."""


def sniff(data: bytes) -> str | None:
    """Best-effort media type from magic bytes."""
    head = data[:16]
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if head[4:8] == b"ftyp":
        return "video/mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    if len(data) > 376 and data[0] == 0x47 and data[188] == 0x47 and data[376] == 0x47:
        return "video/mp2t"
    return None


def classify(content_type: str, data: bytes | None = None) -> str | None:
    """'image', 'video' or None (not something we censor)."""
    ct = content_type.split(";")[0].strip().lower()
    if ct in GENERIC_TYPES and data:
        ct = sniff(data) or ct
    if ct in IMAGE_TYPES:
        return "image"
    if ct in VIDEO_TYPES:
        return "video"
    return None


class ResultCache:
    """Byte-bounded LRU with per-key locking, so concurrent requests for one file compute once."""

    def __init__(self, max_bytes: int = 256 * 1024 * 1024):
        self.max_bytes = max_bytes
        self._items: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}

    def get_or_compute(self, key: str, fn: Callable[[], tuple[bytes, str]]) -> tuple[bytes, str]:
        with self._lock:
            hit = self._items.get(key)
            if hit is not None:
                self._items.move_to_end(key)
                return hit
            klock = self._key_locks.setdefault(key, threading.Lock())
        with klock:
            with self._lock:
                hit = self._items.get(key)
                if hit is not None:
                    self._items.move_to_end(key)
                    return hit
            try:
                value = fn()
            finally:
                with self._lock:
                    self._key_locks.pop(key, None)
            with self._lock:
                self._items[key] = value
                self._size += len(value[0])
                while self._size > self.max_bytes and len(self._items) > 1:
                    _, (old, _) = self._items.popitem(last=False)
                    self._size -= len(old)
            return value


@dataclass
class VideoInfo:
    width: int
    height: int
    fps: float
    start_time: float
    has_audio: bool


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, **kw)


def probe_video(path: str) -> VideoInfo:
    if not shutil.which("ffprobe"):
        raise MediaError("ffprobe/ffmpeg not found in PATH")
    r = _run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path])
    if r.returncode != 0:
        raise MediaError(f"ffprobe failed: {r.stderr.decode(errors='replace')[:200]}")
    info = json.loads(r.stdout or b"{}")
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None or not video.get("width"):
        raise MediaError("no video stream")
    num, _, den = (video.get("avg_frame_rate") or video.get("r_frame_rate") or "25/1").partition("/")
    try:
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 25.0
    if not 1 <= fps <= 240:
        fps = 25.0
    try:
        start = float(video.get("start_time") or info.get("format", {}).get("start_time") or 0)
    except ValueError:
        start = 0.0
    return VideoInfo(int(video["width"]), int(video["height"]), fps, start,
                     any(s.get("codec_type") == "audio" for s in streams))


class MediaCensor:
    """Detects and censors pictures and videos according to the live `Settings`."""

    def __init__(self, engine: CensorEngine, settings: Settings, cache_bytes: int = 256 * 1024 * 1024,
                 workers: int = 2):
        self.engine = engine
        self._settings = settings
        self._lock = threading.Lock()
        self._cache = ResultCache(cache_bytes)
        # The model already uses every core for one picture; this only bounds queued work.
        self._slots = threading.BoundedSemaphore(max(1, workers))

    # ------------------------------------------------------------------ settings

    def apply_settings(self, settings: Settings) -> None:
        import copy
        with self._lock:
            self._settings = copy.deepcopy(settings)

    def active(self) -> bool:
        s = self.settings()
        return s.proxy_enabled and not s.paused

    def settings(self) -> Settings:
        with self._lock:
            return self._settings

    def _settings_key(self, s: Settings) -> str:
        data = s.to_json()
        for k in ("fps", "monitors", "paused", "track_fps", "proxy_port", "ignore_hosts", "fail_open",
                  "max_video_mb"):
            data.pop(k, None)
        return hashlib.sha1(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]

    # ------------------------------------------------------------------ detection

    def _detect(self, image: np.ndarray, s: Settings) -> list[Detection]:
        dets = self.engine.detect(image, tile_size=s.tile_size)
        return [d for d in dets if d.label in s.classes and d.score >= s.score_threshold]

    # ------------------------------------------------------------------ public API

    def censor(self, data: bytes, content_type: str) -> tuple[bytes, str]:
        """Return (censored bytes, content type). Raises MediaError if it cannot be analyzed."""
        s = self.settings()
        kind = classify(content_type, data)
        if kind is None:
            raise MediaError(f"unsupported type {content_type!r}")
        if not s.classes:
            return data, content_type
        sniffed = sniff(data)
        if kind == "video" and sniffed == "image/gif":
            content_type = "image/gif"
        key = hashlib.sha256(data).hexdigest() + self._settings_key(s)
        with self._slots:
            if kind == "image":
                return self._cache.get_or_compute(key, lambda: self._censor_image(data, content_type, s))
            if not s.censor_video:
                return data, content_type
            return self._cache.get_or_compute(key, lambda: self._censor_video(data, content_type, s))

    # ------------------------------------------------------------------ images

    def _censor_image(self, data: bytes, content_type: str, s: Settings) -> tuple[bytes, str]:
        ct = content_type.split(";")[0].strip().lower()
        if ct in GENERIC_TYPES:
            ct = sniff(data) or ct
        buf = np.frombuffer(data, np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_UNCHANGED)
        if img is None:
            raise MediaError("could not decode image")
        alpha = None
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        elif img.shape[2] == 4:
            alpha = img[:, :, 3]
            img = np.ascontiguousarray(img[:, :, :3])
        if img.dtype != np.uint8:
            img = cv2.normalize(img, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
        h, w = img.shape[:2]
        if min(h, w) < s.min_image_px:
            return data, content_type
        dets = self._detect(img, s)
        if not dets:
            return data, content_type
        out = censor_image(img, dets, s.style, s.padding)
        if alpha is not None:
            # Covered areas must be opaque, or the transparent pixels would reveal nothing but also
            # leave the block invisible.
            alpha = alpha.copy()
            for d in dets:
                from censor_core.censor import expand_box
                x1, y1, x2, y2 = expand_box(d, s.padding, w, h)
                alpha[y1:y2, x1:x2] = 255
            out = np.dstack([out, alpha])
        return self._encode(out, ct), ct

    @staticmethod
    def _encode(img: np.ndarray, ct: str) -> bytes:
        if ct == "image/png":
            ok, enc = cv2.imencode(".png", img)
        elif ct == "image/webp":
            ok, enc = cv2.imencode(".webp", img, [cv2.IMWRITE_WEBP_QUALITY, 92])
        elif ct == "image/bmp":
            ok, enc = cv2.imencode(".bmp", img)
        else:
            ok, enc = cv2.imencode(".jpg", img[:, :, :3], [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            raise MediaError("could not encode image")
        return enc.tobytes()

    # ------------------------------------------------------------------ video

    def _censor_video(self, data: bytes, content_type: str, s: Settings) -> tuple[bytes, str]:
        if len(data) > s.max_video_mb * 1024 * 1024:
            raise MediaError(f"video larger than {s.max_video_mb} MB")
        ct = content_type.split(";")[0].strip().lower()
        if ct in GENERIC_TYPES:
            ct = sniff(data) or ct
        with tempfile.TemporaryDirectory(prefix="beta-blocker-") as tmp:
            src = os.path.join(tmp, "in")
            with open(src, "wb") as f:
                f.write(data)
            info = probe_video(src)
            out_path, out_ct = self._transcode(src, tmp, info, ct, s)
            with open(out_path, "rb") as f:
                return f.read(), out_ct

    def _transcode(self, src: str, tmp: str, info: VideoInfo, ct: str, s: Settings) -> tuple[str, str]:
        w, h = info.width - info.width % 2, info.height - info.height % 2
        gif = ct == "image/gif"
        ts = ct == "video/mp2t"
        if gif:
            out_path, out_ct = os.path.join(tmp, "out.gif"), "image/gif"
            enc = ["-vf", "split[a][b];[a]palettegen[p];[b][p]paletteuse", "-loop", "0"]
            extra_in: list[str] = []
        elif ts:
            out_path, out_ct = os.path.join(tmp, "out.ts"), "video/mp2t"
            enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-f", "mpegts", "-output_ts_offset", f"{info.start_time:.6f}"]
            extra_in = []
        else:
            out_path, out_ct = os.path.join(tmp, "out.mp4"), "video/mp4"
            enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-movflags", "+faststart"]
            extra_in = []
        audio_map = ["-map", "1:a?"] if info.has_audio and not gif else []

        decoder = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-i", src, "-an", "-vf", f"scale={w}:{h}", "-f", "rawvideo",
             "-pix_fmt", "bgr24", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        encoder = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
             "-r", f"{info.fps:.5f}", "-i", "-", *(["-i", src] if audio_map else []), "-map", "0:v",
             *audio_map, *extra_in, *enc, out_path],
            stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self._pump_frames(decoder, encoder, w, h, info.fps, s)
        except BaseException:
            decoder.kill()
            encoder.kill()
            raise
        finally:
            for p in (decoder, encoder):
                if p.stdout:
                    p.stdout.close()
        enc_err = encoder.stderr.read().decode(errors="replace") if encoder.stderr else ""
        if encoder.wait() != 0:
            raise MediaError(f"encoding failed: {enc_err[:200]}")
        if decoder.wait() != 0:
            raise MediaError("decoding failed")
        return out_path, out_ct

    def _pump_frames(self, decoder, encoder, w: int, h: int, fps: float, s: Settings) -> None:
        """Detect on every `step`-th frame; frames in between use the boxes of both neighbors."""
        frame_bytes = w * h * 3
        step = max(1, round(fps * 0.2))
        # Video moves, so cover a little more than for stills.
        padding = s.padding + 0.1
        pending: list[np.ndarray] = []
        prev: list[Detection] = []

        def emit(frame: np.ndarray, dets: list[Detection]) -> None:
            out = censor_image(frame, dets, s.style, padding) if dets else frame
            try:
                encoder.stdin.write(out.tobytes())
            except (BrokenPipeError, OSError) as exc:
                raise MediaError("encoder closed unexpectedly") from exc

        index = 0
        while True:
            raw = decoder.stdout.read(frame_bytes)
            if len(raw) < frame_bytes:
                break
            frame = np.frombuffer(raw, np.uint8).reshape(h, w, 3)
            if index % step == 0:
                dets = self._detect(frame, s)
                for f in pending:
                    emit(f, prev + dets)
                pending.clear()
                emit(frame, dets)
                prev = dets
            else:
                pending.append(frame)
            index += 1
        for f in pending:
            emit(f, prev)
        encoder.stdin.close()
