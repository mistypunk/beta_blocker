# Beta Blocker

Censors nudity in images and videos before you see them. Everything runs locally on the CPU; nothing is sent over the internet.

Beta Blocker has two modes, which can be used together:

- **Proxy:** a local proxy (mitmproxy) intercepts images and videos delivered over HTTP/HTTPS, covers the detected areas and hands the already-censored file to the browser or app.
- **Screen:** captures the screen, detects nudity and covers the regions with a transparent, always-on-top, click-through overlay. Works with any program.

Detection uses the [NudeNet](https://github.com/notAI-tech/NudeNet) model through the [`censor_core`](https://github.com/mistypunk/censorship_model) package.

## Download

Get the binary for your platform from the [latest release](https://github.com/mistypunk/beta_blocker/releases/latest):

| System | File |
|---|---|
| Windows | `BetaBlocker.exe` |
| Linux (X11) | `beta-blocker-linux-x86_64` |
| macOS (Apple Silicon) | `beta-blocker-macos-arm64` |

Requirements:

- [`ffmpeg`](https://ffmpeg.org/download.html) on the `PATH`, to censor videos.
- Linux and macOS: `chmod +x <file>` before running.
- Unsigned binaries may trigger warnings (SmartScreen on Windows; on macOS, right-click > Open).
- Windows and macOS builds have not yet been tested on real machines.

## Usage

```bash
beta-blocker                 # tray + settings window; proxy on 127.0.0.1:8899
beta-blocker --headless      # proxy only, no UI
beta-blocker --install-ca    # generate the local CA and try to trust it
beta-blocker --system-proxy  # set the system proxy while running (Windows, GNOME)
beta-blocker --port 9000     # use another port
beta-blocker-screen          # screen mode only
```

Proxy setup:

1. **Trust the local CA** with `--install-ca` (or import `~/.config/beta-blocker/mitm/mitmproxy-ca-cert.pem`). Without it, HTTPS fails with certificate errors. The CA key stays on your machine; never share it.
2. **Point your browser/app at the proxy** (`127.0.0.1:8899`), or use `--system-proxy`.

All options (classes to censor, style, sensitivity, monitors) live in the settings window and apply immediately. The config file is `~/.config/beta-blocker/config.json` on Linux, `%APPDATA%\beta-blocker\config.json` on Windows and `~/Library/Application Support/beta-blocker` on macOS.

Censor styles: *Redact bar*, *Pink mosaic*, *Scanline blur*, *Glitch*, *ASCII* and *β Stamp*.

### Linux: transparent proxy, no browser configuration

```bash
sudo scripts/transparent.sh install   # one-time setup: group, firewall helper, restricted sudoers entry
beta-blocker --install-ca
```

While the app is running, all HTTP/HTTPS traffic on the machine goes through the proxy; on exit the redirect is removed. A watchdog removes the rules if the app is killed. To remove everything: `sudo scripts/transparent.sh uninstall`.

## Limitations

- Videos are downloaded and reprocessed in full before playback (default limit: 200 MB). Adaptive fMP4 streaming (DASH) is not supported.
- Files that cannot be analyzed are blocked (HTTP 451) by default; an option lets them through.
- Apps using certificate pinning reject the CA. Those hosts are automatically bypassed and not censored.
- The proxy only sees HTTP(S) traffic: `data:`/`blob:` URIs, video calls and cached content do not pass through it.
- Screen mode requires X11 on Linux (Wayland is not supported).
- `--system-proxy` is available on Windows/GNOME only, and the transparent proxy on Linux only. On macOS, configure the proxy manually.

## Development

```bash
python -m venv .venv
.venv/bin/pip install -e ../censorship_model      # censorship_model checked out next to this repo
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest -q
```

To build a binary for your platform:

```bash
.venv/bin/pip install pyinstaller
.venv/bin/python packaging/build.py               # output in dist/
```

Official binaries are built by GitHub Actions (`.github/workflows/build.yml`) on every `v*` tag and attached to the release. Architecture notes are in [`CLAUDE.md`](CLAUDE.md).

## License

[AGPL-3.0](LICENSE), inherited from NudeNet.
