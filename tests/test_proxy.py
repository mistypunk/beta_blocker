import http.server
import shutil
import socket
import subprocess
import threading
import urllib.request

import cv2
import numpy as np
import pytest

from beta_blocker.config import Settings, Style
from beta_blocker.proxy.media import MediaCensor, MediaError, classify, sniff
from beta_blocker.proxy.server import ProxyServer
from censor_core import Detection

BOX = Detection("FEMALE_BREAST_EXPOSED", 0.9, 40, 40, 80, 80)


class StubEngine:
    def __init__(self, dets):
        self.dets = dets
        self.calls = 0

    def detect(self, image, tile_size=None, **kw):
        self.calls += 1
        return list(self.dets)


def settings(**kw):
    s = Settings(classes=frozenset({"FEMALE_BREAST_EXPOSED"}), score_threshold=0.3, padding=0.0,
                 style=Style(kind="solid", shape="rect", color="#ff0000"))
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def photo(w=240, h=200):
    rng = np.random.default_rng(1)
    return rng.integers(0, 255, (h, w, 3), dtype=np.uint8)


def is_red(img, x, y):
    b, g, r = (int(v) for v in img[y, x][:3])
    return r > 200 and g < 60 and b < 60


@pytest.mark.parametrize("ext,ct", [(".png", "image/png"), (".jpg", "image/jpeg"), (".webp", "image/webp")])
def test_image_is_covered(ext, ct):
    data = cv2.imencode(ext, photo())[1].tobytes()
    out, out_ct = MediaCensor(StubEngine([BOX]), settings()).censor(data, ct)
    img = cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_COLOR)
    assert out_ct == ct and img.shape[:2] == (200, 240)
    assert is_red(img, 80, 80)
    assert not is_red(img, 200, 20)


def test_image_without_detection_is_returned_untouched():
    data = cv2.imencode(".png", photo())[1].tobytes()
    out, _ = MediaCensor(StubEngine([]), settings()).censor(data, "image/png")
    assert out is data


def test_detections_are_filtered_by_class_and_score():
    data = cv2.imencode(".png", photo())[1].tobytes()
    low = Detection("FEMALE_BREAST_EXPOSED", 0.1, 40, 40, 80, 80)
    other = Detection("FEET_EXPOSED", 0.9, 40, 40, 80, 80)
    out, _ = MediaCensor(StubEngine([low, other]), settings()).censor(data, "image/png")
    assert out is data


def test_alpha_is_kept_and_covered_area_opaque():
    rgba = np.dstack([photo(), np.zeros((200, 240), np.uint8)])
    data = cv2.imencode(".png", rgba)[1].tobytes()
    out, _ = MediaCensor(StubEngine([BOX]), settings()).censor(data, "image/png")
    img = cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_UNCHANGED)
    assert img.shape[2] == 4 and img[80, 80, 3] == 255 and img[10, 10, 3] == 0


def test_tiny_images_are_skipped():
    data = cv2.imencode(".png", photo(32, 32))[1].tobytes()
    eng = StubEngine([BOX])
    out, _ = MediaCensor(eng, settings()).censor(data, "image/png")
    assert out is data and eng.calls == 0


def test_corrupt_image_raises():
    with pytest.raises(MediaError):
        MediaCensor(StubEngine([]), settings()).censor(b"not an image", "image/png")


def test_results_are_cached_per_settings():
    data = cv2.imencode(".png", photo())[1].tobytes()
    eng = StubEngine([BOX])
    mc = MediaCensor(eng, settings())
    mc.censor(data, "image/png")
    mc.censor(data, "image/png")
    assert eng.calls == 1
    mc.apply_settings(settings(style=Style(kind="solid", shape="rect", color="#00ff00")))
    mc.censor(data, "image/png")
    assert eng.calls == 2


@pytest.mark.parametrize("style", ["pixelate", "blur", "stripes", "sticker", "solid"])
@pytest.mark.parametrize("shape", ["rect", "rounded", "ellipse"])
def test_every_style_changes_pixels(style, shape):
    data = cv2.imencode(".png", photo())[1].tobytes()
    s = settings(style=Style(kind=style, shape=shape))
    out, _ = MediaCensor(StubEngine([BOX]), s).censor(data, "image/png")
    a = cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_COLOR)
    b = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    assert not np.array_equal(a[80, 80], b[80, 80]) or not np.array_equal(a[60:100, 60:100], b[60:100, 60:100])
    assert np.array_equal(a[:30], b[:30])


def test_classify_and_sniff():
    assert classify("image/jpeg; charset=x") == "image"
    assert classify("video/mp4") == "video"
    assert classify("text/html") is None
    assert classify("application/octet-stream", b"\x89PNG\r\n\x1a\n" + b"0" * 20) == "image"
    assert sniff(b"GIF89a....") == "image/gif"


needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def make_video(tmp_path, ext="mp4", audio=True, seconds=2):
    out = tmp_path / f"v.{ext}"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=25:duration={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=duration={seconds}"]
    cmd += ["-pix_fmt", "yuv420p", str(out)]
    subprocess.run(cmd, check=True)
    return out.read_bytes()


def decode_frames(data, tmp_path):
    p = tmp_path / "dec.mp4"
    p.write_bytes(data)
    cap = cv2.VideoCapture(str(p))
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            return frames
        frames.append(f)


@needs_ffmpeg
def test_video_is_covered_and_keeps_audio(tmp_path):
    data = make_video(tmp_path)
    out, ct = MediaCensor(StubEngine([BOX]), settings()).censor(data, "video/mp4")
    assert ct == "video/mp4"
    frames = decode_frames(out, tmp_path)
    assert len(frames) == 50
    assert all(is_red(f, 80, 80) for f in frames[::7])
    p = tmp_path / "o.mp4"
    p.write_bytes(out)
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(p)],
                             capture_output=True, text=True).stdout.split()
    assert "audio" in streams and "video" in streams


@needs_ffmpeg
def test_video_in_between_frames_use_neighbor_boxes(tmp_path):
    class Moving:
        n = 0

        def detect(self, image, tile_size=None, **kw):
            self.n += 1
            return [Detection("FEMALE_BREAST_EXPOSED", 0.9, 10 + 40 * self.n, 40, 60, 60)]

    data = make_video(tmp_path, audio=False)
    out, _ = MediaCensor(Moving(), settings()).censor(data, "video/mp4")
    frames = decode_frames(out, tmp_path)
    # Frame 3 sits between detections at x=50..110 and x=90..150: both areas must be covered.
    assert is_red(frames[3], 60, 60) and is_red(frames[3], 140, 60)


@needs_ffmpeg
def test_oversized_video_is_refused(tmp_path):
    data = make_video(tmp_path, audio=False, seconds=1)
    with pytest.raises(MediaError):
        MediaCensor(StubEngine([BOX]), settings(max_video_mb=0)).censor(data, "video/mp4")


@needs_ffmpeg
def test_gif_stays_gif(tmp_path):
    g = tmp_path / "a.gif"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=10:duration=1",
                    str(g)], check=True)
    out, ct = MediaCensor(StubEngine([Detection("FEMALE_BREAST_EXPOSED", 0.9, 20, 20, 40, 40)]),
                          settings()).censor(g.read_bytes(), "image/gif")
    assert ct == "image/gif" and out[:3] == b"GIF"


# ---------------------------------------------------------------------- end to end through the proxy

class Origin(http.server.BaseHTTPRequestHandler):
    files: dict[str, tuple[bytes, str]] = {}
    seen_range: list = []

    def do_GET(self):
        Origin.seen_range.append(self.headers.get("Range"))
        body, ct = self.files.get(self.path, (b"hello", "text/plain"))
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def stack(tmp_path):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Origin)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Origin.files = {}
    Origin.seen_range = []
    mc = MediaCensor(StubEngine([BOX]), settings())
    proxy = ProxyServer(mc, free_port(), conf=tmp_path / "mitm")
    proxy.start()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": f"http://127.0.0.1:{proxy.port}"}))
    yield f"http://127.0.0.1:{srv.server_port}", opener, mc, proxy
    proxy.stop()
    srv.shutdown()


def test_proxy_censors_image_and_passes_other_content(stack):
    base, opener, mc, proxy = stack
    Origin.files["/a.png"] = (cv2.imencode(".png", photo())[1].tobytes(), "image/png")
    r = opener.open(base + "/a.png", timeout=20)
    img = cv2.imdecode(np.frombuffer(r.read(), np.uint8), cv2.IMREAD_COLOR)
    assert is_red(img, 80, 80)
    assert opener.open(base + "/page", timeout=20).read() == b"hello"


def test_proxy_serves_ranges_from_censored_copy(stack):
    base, opener, mc, proxy = stack
    Origin.files["/b.png"] = (cv2.imencode(".png", photo())[1].tobytes(), "image/png")
    full = opener.open(base + "/b.png", timeout=20).read()
    req = urllib.request.Request(base + "/b.png", headers={"Range": "bytes=10-19"})
    r = opener.open(req, timeout=20)
    assert r.status == 206 and r.read() == full[10:20]
    assert r.headers["Content-Range"] == f"bytes 10-19/{len(full)}"
    assert set(Origin.seen_range) == {None}  # the origin never saw the Range header


def test_proxy_blocks_or_passes_unanalyzable_media(stack):
    base, opener, mc, proxy = stack
    Origin.files["/bad.png"] = (b"garbage", "image/png")
    with pytest.raises(urllib.error.HTTPError) as e:
        opener.open(base + "/bad.png", timeout=20)
    assert e.value.code == 451
    mc.apply_settings(settings(fail_open=True))
    assert opener.open(base + "/bad.png", timeout=20).read() == b"garbage"


def test_proxy_pause_passes_everything(stack):
    base, opener, mc, proxy = stack
    data = cv2.imencode(".png", photo())[1].tobytes()
    Origin.files["/c.png"] = (data, "image/png")
    mc.apply_settings(settings(paused=True))
    assert opener.open(base + "/c.png", timeout=20).read() == data


@pytest.mark.skipif(not shutil.which("openssl"), reason="openssl not installed")
def test_https_image_is_censored_with_trusted_ca(tmp_path):
    import ssl

    key, crt = tmp_path / "k.pem", tmp_path / "c.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out",
                    str(crt), "-days", "1", "-subj", "/CN=localhost"], check=True, capture_output=True)
    origin = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Origin)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, key)
    origin.socket = ctx.wrap_socket(origin.socket, server_side=True)
    threading.Thread(target=origin.serve_forever, daemon=True).start()
    Origin.files = {"/s.jpg": (cv2.imencode(".jpg", photo())[1].tobytes(), "image/jpeg")}

    proxy = ProxyServer(MediaCensor(StubEngine([BOX]), settings()), free_port(), conf=tmp_path / "mitm",
                        ssl_insecure=True)
    proxy.start()
    try:
        client_ctx = ssl.create_default_context(cafile=str(tmp_path / "mitm" / "mitmproxy-ca-cert.pem"))
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"https": f"http://127.0.0.1:{proxy.port}"}),
            urllib.request.HTTPSHandler(context=client_ctx))
        r = opener.open(f"https://localhost:{origin.server_port}/s.jpg", timeout=30)
        img = cv2.imdecode(np.frombuffer(r.read(), np.uint8), cv2.IMREAD_COLOR)
        assert is_red(img, 80, 80)
    finally:
        proxy.stop()
        origin.shutdown()


def test_non_media_is_streamed_not_buffered(stack):
    base, opener, mc, proxy = stack
    big = b"x" * (3 * 1024 * 1024)
    Origin.files["/big.bin"] = (big, "application/zip")
    assert opener.open(base + "/big.bin", timeout=30).read() == big


@pytest.mark.skipif(not shutil.which("openssl"), reason="openssl not installed")
def test_host_whose_client_rejects_our_ca_is_passed_through_afterwards(tmp_path):
    import ssl

    key, crt = tmp_path / "k.pem", tmp_path / "c.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out",
                    str(crt), "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"],
                   check=True, capture_output=True)
    origin = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Origin)
    sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    sctx.load_cert_chain(crt, key)
    origin.socket = sctx.wrap_socket(origin.socket, server_side=True)
    threading.Thread(target=origin.serve_forever, daemon=True).start()
    data = cv2.imencode(".jpg", photo())[1].tobytes()
    Origin.files = {"/s.jpg": (data, "image/jpeg")}

    notices = []
    proxy = ProxyServer(MediaCensor(StubEngine([BOX]), settings()), free_port(), conf=tmp_path / "mitm" / "x",
                        ssl_insecure=True, on_notice=notices.append)
    proxy.start()
    try:
        # This client trusts only the origin's own certificate (like Node with a bundled CA list).
        ctx = ssl.create_default_context(cafile=str(crt))
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"https": f"http://127.0.0.1:{proxy.port}"}),
            urllib.request.HTTPSHandler(context=ctx))
        url = f"https://localhost:{origin.server_port}/s.jpg"
        with pytest.raises(Exception):
            opener.open(url, timeout=20)  # first attempt: the forged certificate is rejected
        r = opener.open(url, timeout=20)  # retry: the host is no longer intercepted
        assert r.read() == data
        assert "localhost" in proxy.addon.learned and notices
        assert (tmp_path / "mitm" / "passthrough.txt").read_text().strip() == "localhost"
    finally:
        proxy.stop()
        origin.shutdown()


def test_notifier_batches_events_into_one_message():
    import time

    from beta_blocker.proxy.notify import Notifier

    sent = []
    n = Notifier(interval=0.2, send=lambda t, b: sent.append(b))
    for host, kind in [("a.com", "image"), ("a.com", "image"), ("b.com", "video")]:
        n.censored(host, kind)
    time.sleep(0.6)
    assert len(sent) == 1 and "3 item(s)" in sent[0] and "a.com" in sent[0] and "1 video" in sent[0]
