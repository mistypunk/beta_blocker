"""Build a single-file executable for the current OS.

    python packaging/build.py

Output: dist/BetaBlocker.exe (Windows) or dist/beta-blocker (Linux).
Requires the app, censor-core and pyinstaller to be installed in the running interpreter.
"""

from __future__ import annotations

import platform
import sys
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent.parent

# Qt modules the app never imports; excluding them keeps the binary smaller.
EXCLUDED_QT = [
    "QtQml", "QtQuick", "QtQuickWidgets", "QtNetwork", "QtOpenGL", "QtOpenGLWidgets",
    "QtPdf", "QtPdfWidgets", "QtSql", "QtTest", "QtXml", "QtDBus", "QtConcurrent",
    "QtDesigner", "QtHelp", "QtPrintSupport", "QtSvg", "QtSvgWidgets", "QtUiTools",
]


def make_icons(out_dir: Path) -> Path:
    """Render the β mark into .ico/.png files for the executable. Returns the icon path."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication, QImageWriter

    from beta_blocker.theme import render_mark

    _app = QGuiApplication.instance() or QGuiApplication([])
    out_dir.mkdir(parents=True, exist_ok=True)
    png = out_dir / "beta-blocker.png"
    render_mark(256).save(str(png))
    ico = out_dir / "beta-blocker.ico"
    writer = QImageWriter(str(ico), b"ico")
    if not writer.write(render_mark(256)):
        return png
    return ico


def main() -> None:
    is_windows = sys.platform == "win32"
    name = "BetaBlocker" if is_windows else "beta-blocker"
    args = [
        str(ROOT / "packaging" / "entry.py"),
        "--name", name,
        "--onefile",
        "--noconfirm",
        "--clean",
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        # The NudeNet model ships as package data; fonts and images are ours.
        "--collect-data", "nudenet",
        "--collect-data", "beta_blocker",
        "--icon", str(make_icons(ROOT / "build" / "icons")),
        # mitmproxy loads addons/certs/protocols dynamically. ffmpeg must be installed separately.
        "--collect-all", "mitmproxy",
        "--collect-all", "mitmproxy_rs",
        "--exclude-module", "tkinter",
    ]
    for mod in EXCLUDED_QT:
        args += ["--exclude-module", f"PySide6.{mod}"]
    if is_windows:
        args.append("--windowed")  # no console window

    print(f"Building {name} for {platform.system()} {platform.machine()}")
    PyInstaller.__main__.run(args)


if __name__ == "__main__":
    main()
