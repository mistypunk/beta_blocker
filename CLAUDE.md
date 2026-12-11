# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Beta Blocker: desktop app (target: Windows .exe + Linux) that captures the screen, detects nudity with the sibling `censor_core` package (`../censorship_model`, NudeNet ONNX, CPU-only), and covers regions with an always-on-top, click-through overlay. Works across all apps (browser, Discord) because it operates on screen pixels. All code, comments, docstrings and messages are in English (professional tone); the README is in Portuguese. License AGPL-3.0 (inherited from NudeNet).

## Commands

```bash
python -m venv .venv
.venv/bin/pip install -e ../censorship_model && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest -q                                   # unit tests (no display needed)
.venv/bin/pytest tests/test_tracker.py::TestVisibleOverlay
.venv/bin/beta-blocker --settings --debug
XDG_CONFIG_HOME=/tmp/bb .venv/bin/beta-blocker   # isolated config; put {"classes": ["FACE_FEMALE","FACE_MALE"]} in /tmp/bb/beta-blocker/config.json for a safe manual test (covers faces)
.venv/bin/pip install pyinstaller && .venv/bin/python packaging/build.py   # single-file binary in dist/
```

## Branch `feature/mitm-proxy`: proxy mode (default entry point `beta-blocker`)

Instead of capturing the screen, a local mitmproxy intercepts HTTP(S) responses and rewrites images/videos with the censored version. The screen modules (`app.py`, `worker.py`, `tracker.py`, `motion.py`, `overlay.py`, `capture.py`, `x11_uncover.py`, `winapi.py`, `styles.py`) are untouched and still run via `beta-blocker-screen`.

- `proxy_app.py`: CLI (`--headless`, `--system-proxy`, `--install-ca`, `--print-ca`, `--port`), starts `ProxyServer` + Qt tray/`SettingsWindow` (constructed with `monitors=None` = proxy mode). `tray.py` holds the tray shared with `app.py`.
- `proxy/addon.py` (`BetaBlockerAddon`): `request` strips `Range`/`If-Range` (the whole file is needed) and drops `image/avif|jxl` from `Accept`; `response` runs `MediaCensor.censor` in an executor, then re-serves ranges from the censored copy, drops ETag/Last-Modified, sets `Cache-Control: private, no-cache`. Unanalyzable media -> 451 unless `fail_open`. Paused -> untouched.
- `proxy/media.py` (`MediaCensor`): bytes in/out. Images via OpenCV (alpha kept; covered area made opaque; images under `min_image_px` skipped). Video/GIF via ffmpeg pipes: decode raw BGR, detect every ~0.2 s, frames in between are covered with the union of the neighboring detections' boxes, re-encode (mp4/H.264, mpegts for HLS segments with `-output_ts_offset`, gif via palette). Results cached (byte-bounded LRU, per-key lock, key = content hash + style/class settings).
- `proxy/render.py`: Qt-free port of the styles (`styles.py`) using OpenCV. `proxy/server.py`: mitmproxy `DumpMaster` on its own asyncio loop in a thread; CA lives in `config_path().parent/"mitm"`. `proxy/system.py`: OS proxy (Windows registry, GNOME gsettings) and CA install.
- On-demand system-wide mode (Linux, default when the helper is installed; `--no-redirect` disables): `scripts/transparent.sh install` creates group `beta-blocker`, installs the root-owned `scripts/fw-helper` to `/usr/local/lib/beta-blocker/` and a sudoers entry allowing only `fw-helper up <pid>|down` without a password. `proxy/firewall.py`: `reexec_in_group` re-execs the app under group `beta-blocker` via `newgrp` (that group is exempt from the redirect, otherwise the proxy's upstream traffic would loop), `enable()` calls the helper once the proxy listens, `disable()` runs first on shutdown. The helper loads an nftables table redirecting TCP 80/443 (rejecting UDP 443) to port 8898 and starts a watchdog that deletes the table when the app pid dies. Nothing starts at boot. Tray (`tray.py`): left and right click open the same menu at the cursor (Settings, Pause, Quit).
- Addon extras: `responseheaders` streams anything that is not image/video (generic octet-stream only buffered up to 32 MB) and blocks oversized videos early; `tls_failed_client` ("does not trust" errors only) adds the host to `ignore_hosts` and `passthrough.txt` (next to the `mitm/` dir) and notifies; `DEFAULT_PASSTHROUGH` hosts are never decrypted. `proxy/notify.py` throttles desktop notifications (`notify-send`).
- Switches: `Settings.proxy_enabled` (default on; off removes the redirect through `firewall.Redirect` and `MediaCensor.active()` makes the addon pass everything through) and `Settings.screen_enabled` (default off; `screen.ScreenCensor` creates/destroys the overlays + `DetectionWorker` at runtime, sharing the proxy's `CensorEngine`). Both are checkboxes in the window header and entries in the tray menu (`Tray(toggles=...)`); `proxy_app.run_ui.apply` reverts a switch if the firewall/monitors refuse.
- Tests: `tests/test_proxy.py` uses a stub engine (no model), real ffmpeg, a local origin server and the real proxy (including an HTTPS test that trusts the generated CA).

## Architecture of the screen mode (`src/beta_blocker/`)

`app.py` (`BetaBlockerApp`) owns the tray icon, the `SettingsWindow`, one `OverlayWindow` per monitor and the `DetectionWorker`. Settings live in `config.py` (`Settings`/`Style` dataclasses, JSON at `config_path()`), are edited live in `settings_window.py` (emits `settings_changed`), pushed to the worker via `apply_settings` (copied under a lock) and to overlays via `set_style`, and saved with a debounce. The engine is created with all classes and a low threshold; the worker filters by the user's classes/threshold so those changes never reload the model.

Two loops in `worker.py`:
- **Tracking loop** (`DetectionWorker.run`, QThread, `track_fps` ≈30 while anything is covered, 8 fps idle): `ScreenGrabber.grab` → `RegionTracker.track` (move regions with their content) → merge finished detections (`add_detections`) → `prune` → `shown_rects` → `make_patch` (cached per region) → `regions_ready(monitor_index, list[RegionView])` → `OverlayWindow.set_regions` on the UI thread.
- **Detection loop** (background thread, up to `fps` passes/s): takes the latest frame, runs `CensorEngine.detect` only on tiles that changed since its last pass or lie under existing regions (`_tile_filter`, `tile_filter=` in censor_core), filters by user classes/threshold, queues a `DetectionResult` (with its source frame) for the tracking loop.

mss monitors are mapped to `QScreen`s by connector name, then by position×DPR (`app.match_screen`).

Key design points:
- **Motion (`motion.py`)**: `estimate_motion` = coarse masked `TM_CCOEFF_NORMED` template match of the region's surroundings at 1/4 scale (unambiguous on repetitive text, where pure LK aliases to the wrong line) + Lucas-Kanade refinement at 1/2 scale. The area under our own overlay (`covered`) is masked in the template and flattened to the mean in the search image.
- **Tracker (`tracker.py`)**: regions keep a `history` of (time, rect); a late detection is matched against `rect_at(det_time)` and shifted by the region's motion since, so detections never spawn duplicates at stale positions (unplaceable new detections are dropped). Overlapping regions are merged. `find_static_edge` detects content sliding under something static (toolbar/header) and sets a `Clip` so the block shrinks at that edge instead of being drawn over it; `_slide_under` is the fallback when tracking stalls on the static area. Flat, untrackable surroundings get a short recheck (`flat_recheck_after`).
- **Overlay (`overlay.py`)** paints an opaque color and clips the window with `setMask`, so it works without a compositor (i3). An empty mask means "no mask" in Qt, so the window is hidden when there are no regions. Rects arrive in physical pixels and are converted to logical with outward rounding (`to_logical`). `X11BypassWindowManagerHint` keeps tiling WMs from managing it.
- **Release rules** depend on `winapi.exclude_from_capture`: overlay excluded (Windows 10 2004+) → regions need re-detection within `confirm_timeout`; overlay visible in capture (X11) → the detector cannot see under a block, so regions live while trackable and are released for a re-check after `recheck_after`.
- **Brand / theme**: `theme.py` holds the identity (colors, the three bundled OFL fonts in `assets/fonts`, the app-wide QSS, the pixel-art tray icon and the β mark used for window/exe icons). `theme.ensure_applied()` is called by `SettingsWindow` and `Tray`, so both the screen and proxy entry points get it. Pink (`#FF2E93`) marks only active/censored state.
- **Styles**: `config.STYLE_KINDS` = redact, mosaic, scanline, glitch, ascii, stamp; older kinds are migrated on load (`LEGACY_STYLE_KINDS`). `brand_render.py` renders all six with NumPy/OpenCV (used by the proxy via a hook in `proxy/render.py`, and by `styles.make_patch` for content styles). `styles.py` paints the overlay/preview: redact and stamp with QPainter (crisp β), content styles from the worker-rendered patch. Glitch is animated: the worker re-renders its patch ~12×/s. Content styles must destroy detail (`tests/test_brand_render.py` checks edge correlation).
- mss objects are not thread-safe: `ScreenGrabber` is created inside the tracking thread.

## Gotchas

- Live motion benchmarks (scroll / video / browser-with-toolbar, measuring exposure and stray blocks) were run ad hoc from a scratch script, not part of the repo; unit tests cover the tracker with synthetic pages.
- picom shadows/fading affect the X11 path: `COVER_GAP` in `motion.py` skips shadows; fading delays the overlay's appearance (README documents `shadow-exclude`/`fade-exclude` on the window name "Beta Blocker overlay").
- Wayland is unsupported (no global overlay positioning / unrestricted capture).
- Packaging: `packaging/build.py` (PyInstaller onefile, `--collect-data nudenet` for the model and `beta_blocker` for fonts/images, icon rendered from the β mark into `build/icons`, unused Qt modules excluded — QtSvg is excluded, so QSS images must be PNG). CI (`.github/workflows/build.yml`) checks out `<owner>/censorship_model` next to the repo, tests, builds on windows-latest and ubuntu-22.04, and attaches binaries to releases on `v*` tags.
- Not yet done: testing on real Windows.
