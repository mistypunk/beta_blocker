"""mitmproxy addon: censors pictures and videos in HTTP responses before the app sees them."""

from __future__ import annotations

import asyncio
import logging
import re

from mitmproxy import http

from .media import MediaCensor, MediaError, classify

log = logging.getLogger(__name__)

MEDIA_EXT = re.compile(r"\.(jpe?g|png|webp|bmp|gif|mp4|m4v|webm|mov|mkv|ts|ogv)(\?|$)", re.I)
RANGE_PARSE = re.compile(r"bytes=(\d*)-(\d*)$")


def _wants_media(flow: http.HTTPFlow) -> bool:
    dest = flow.request.headers.get("Sec-Fetch-Dest", "").lower()
    return dest in ("image", "video") or bool(MEDIA_EXT.search(flow.request.path))


class BetaBlockerAddon:
    def __init__(self, censor: MediaCensor):
        self.censor = censor
        self.blocked = 0
        self.censored = 0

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
        if resp is None or resp.status_code not in (200, 206) or self.censor.settings().paused:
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
