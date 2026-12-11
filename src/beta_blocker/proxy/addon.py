"""mitmproxy addon: censors pictures and videos in HTTP responses before the app sees them."""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from mitmproxy import ctx, http

from .media import GENERIC_TYPES, MediaCensor, MediaError, classify

log = logging.getLogger(__name__)

MEDIA_EXT = re.compile(r"\.(jpe?g|png|webp|bmp|gif|mp4|m4v|webm|mov|mkv|ts|ogv)(\?|$)", re.I)
RANGE_PARSE = re.compile(r"bytes=(\d*)-(\d*)$")


def _wants_media(flow: http.HTTPFlow) -> bool:
    dest = flow.request.headers.get("Sec-Fetch-Dest", "").lower()
    return dest in ("image", "video") or bool(MEDIA_EXT.search(flow.request.path))


# Hosts that are never decrypted (the tools we are used with pin or bundle their own CAs).
DEFAULT_PASSTHROUGH = [r"(^|\.)anthropic\.com:", r"(^|\.)claude\.ai:"]
# A generic (octet-stream) body is only buffered for analysis up to this size.
GENERIC_BUFFER_LIMIT = 32 * 1024 * 1024


class BetaBlockerAddon:
    """Censors media; streams everything else untouched; stops decrypting hosts whose client
    rejects our CA (`learned_file` keeps that list across restarts)."""

    def __init__(self, censor: MediaCensor, on_censored=None, on_notice=None,
                 base_ignore: list[str] | None = None, learned_file: Path | None = None):
        self.censor = censor
        self.on_censored = on_censored  # callable(host, kind) when a file was altered
        self.on_notice = on_notice  # callable(text) for things the user should know
        self.blocked = 0
        self.censored = 0
        self.base_ignore = list(DEFAULT_PASSTHROUGH) + list(base_ignore or [])
        self.learned_file = learned_file
        self.learned: set[str] = set()
        if learned_file and learned_file.exists():
            self.learned = {h.strip() for h in learned_file.read_text().splitlines() if h.strip()}

    # ------------------------------------------------------------------ passthrough

    def ignore_patterns(self) -> list[str]:
        return self.base_ignore + [rf"^{re.escape(h)}:" for h in sorted(self.learned)]

    def load(self, loader) -> None:  # called when the addon is added
        ctx.options.update(ignore_hosts=self.ignore_patterns())

    def tls_failed_client(self, data) -> None:
        err = str(getattr(data.conn, "error", "") or "")
        if "does not trust" not in err:  # only certificate rejections, not aborted preconnects
            return
        host = data.context.client.sni or (data.context.server.address or (None,))[0]
        if not host or host in self.learned:
            return
        self.learned.add(host)
        ctx.options.update(ignore_hosts=self.ignore_patterns())
        if self.learned_file:
            try:
                self.learned_file.parent.mkdir(parents=True, exist_ok=True)
                self.learned_file.write_text("\n".join(sorted(self.learned)) + "\n")
            except OSError:
                log.warning("could not save %s", self.learned_file)
        log.warning("client rejects our certificate for %s: no longer inspecting that host", host)
        if self.on_notice:
            self.on_notice(f"{host} is not being inspected: the app does not trust the Beta Blocker certificate.")

    # ------------------------------------------------------------------ headers: stream non-media

    def responseheaders(self, flow: http.HTTPFlow) -> None:
        resp = flow.response
        ctype = resp.headers.get("Content-Type", "")
        kind = classify(ctype)
        try:
            length = int(resp.headers.get("Content-Length", ""))
        except ValueError:
            length = None
        if kind is None:
            generic = ctype.split(";")[0].strip().lower() in GENERIC_TYPES
            if not generic or length is None or length > GENERIC_BUFFER_LIMIT:
                resp.stream = True  # not something we analyze: do not buffer it
            return
        if kind == "video" and length is not None and length > self.censor.settings().max_video_mb * 1024 * 1024:
            if self.censor.settings().fail_open or not self.censor.active():
                resp.stream = True
            else:
                self._unavailable(flow, "video too large")

    # ------------------------------------------------------------------ request side

    def request(self, flow: http.HTTPFlow) -> None:
        if not _wants_media(flow):
            return
        # We need the whole file to analyze it; ranges are served back from the censored copy.
        rng = flow.request.headers.pop("Range", None)
        flow.request.headers.pop("If-Range", None)
        if rng:
            flow.metadata["bb_range"] = rng
        # The decoder has no AVIF/JXL support: ask the server for a format it can read.
        accept = flow.request.headers.get("Accept")
        if accept and "image/" in accept:
            parts = [p for p in accept.split(",") if not re.match(r"\s*image/(avif|jxl)", p)]
            flow.request.headers["Accept"] = ",".join(parts) or "image/jpeg,image/png,image/webp,*/*;q=0.8"

    # ------------------------------------------------------------------ response side

    async def response(self, flow: http.HTTPFlow) -> None:
        resp = flow.response
        if resp is None or resp.status_code not in (200, 206) or not self.censor.active():
            return
        ctype = resp.headers.get("Content-Type", "")
        if resp.stream:
            return
        try:
            body = resp.content
        except ValueError:  # undecodable content-encoding
            body = None
        if not body:
            return
        kind = classify(ctype, body)
        if kind is None:
            return
        if resp.status_code == 206:
            # The server ignored our stripped Range header; a partial body cannot be analyzed.
            return self._unavailable(flow, "partial content")
        try:
            data, new_type = await asyncio.get_running_loop().run_in_executor(
                None, self.censor.censor, body, ctype)
        except MediaError as exc:
            return self._unavailable(flow, str(exc))
        except Exception:  # never let a bug open the gates by crashing the hook silently
            log.exception("censoring failed for %s", flow.request.pretty_url)
            return self._unavailable(flow, "internal error")
        if data is body:
            if not flow.metadata.get("bb_range"):
                return  # nothing to cover and nobody asked for a slice: leave the response alone
        else:
            self.censored += 1
            if self.on_censored:
                self.on_censored(flow.request.host, kind)
        self._finish(flow, data, new_type)

    def _unavailable(self, flow: http.HTTPFlow, reason: str) -> None:
        log.warning("cannot analyze %s: %s (%s)", flow.request.pretty_url, reason,
                    "passing through" if self.censor.settings().fail_open else "blocking")
        if self.censor.settings().fail_open:
            return
        self.blocked += 1
        flow.response = http.Response.make(
            451, b"Blocked by Beta Blocker: media could not be analyzed.",
            {"Content-Type": "text/plain", "Cache-Control": "no-store"})

    def _finish(self, flow: http.HTTPFlow, data: bytes, content_type: str) -> None:
        resp = flow.response
        rng = flow.metadata.get("bb_range")
        resp.headers["Content-Type"] = content_type
        for h in ("ETag", "Last-Modified", "Content-MD5", "Digest", "Content-Range"):
            resp.headers.pop(h, None)
        resp.headers["Cache-Control"] = "private, no-cache"
        resp.headers["Accept-Ranges"] = "bytes"
        m = RANGE_PARSE.match(rng.strip()) if rng else None
        if not m:
            resp.status_code, resp.reason = 200, "OK"
            self._set_body(resp, data)
            return
        total = len(data)
        a, b = m.group(1), m.group(2)
        if a == "":  # suffix range: last N bytes
            start, end = max(0, total - int(b or 0)), total - 1
        else:
            start = int(a)
            end = min(int(b), total - 1) if b else total - 1
        if start >= total or start > end:
            resp.status_code, resp.reason = 416, "Range Not Satisfiable"
            resp.headers["Content-Range"] = f"bytes */{total}"
            self._set_body(resp, b"")
            return
        resp.status_code, resp.reason = 206, "Partial Content"
        resp.headers["Content-Range"] = f"bytes {start}-{end}/{total}"
        self._set_body(resp, data[start : end + 1])

    @staticmethod
    def _set_body(resp: http.Response, body: bytes) -> None:
        # Compressing already-compressed media is pointless; send it as is.
        resp.headers.pop("Content-Encoding", None)
        resp.content = body
