"""Beta Blocker visual identity for Qt: fonts, palette, stylesheet and icons.

Black and signal pink, terminal typography. Pink only marks what is active or censored.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication

from .brand_render import BETA_BITMAP

ASSETS = Path(__file__).resolve().parent / "assets"

VOID = "#07070a"
PANEL = "#111116"
LINE = "#24222c"
GHOST = "#8b8798"
TEXT = "#ece8f1"
PINK = "#ff2e93"
PINK_SOFT = "#ff8cc6"
PINK_DEEP = "#5a0f36"
WARN = "#ffd23f"

DISPLAY = "Chakra Petch"
MONO = "JetBrains Mono"
PIXEL = "Silkscreen"

_fonts_loaded = False


def load_fonts() -> None:
    global _fonts_loaded
    if _fonts_loaded:
        return
    for path in sorted((ASSETS / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(path))
    _fonts_loaded = True


def font(family: str, pixel_size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont(family)
    f.setPixelSize(pixel_size)
    f.setWeight(weight)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return f


STYLESHEET = f"""
* {{ font-family: "{MONO}"; font-size: 13px; color: {TEXT}; }}
QWidget {{ background: {VOID}; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {PINK}; padding: 4px 6px; }}

QFrame#panel {{ background: {PANEL}; border: 1px solid {LINE}; }}
QFrame#panel QWidget {{ background: transparent; }}
QLabel#section {{ font-family: "{PIXEL}"; font-size: 12px; color: {PINK}; }}
QLabel#group {{ font-family: "{PIXEL}"; font-size: 11px; color: {GHOST}; padding-top: 6px; }}
QLabel#wordmark {{ font-family: "{MONO}"; font-size: 20px; font-weight: 700; }}
QLabel#dim, QLabel#hint {{ color: {GHOST}; }}
QLabel#pill {{ font-family: "{PIXEL}"; font-size: 13px; color: {PINK}; border: 1px solid {PINK}; padding: 4px 10px; }}
QLabel#pill[state="paused"] {{ color: {GHOST}; border-color: {GHOST}; }}
QLabel#pill[state="idle"] {{ color: {WARN}; border-color: {WARN}; }}

QPushButton {{ background: transparent; border: 1px solid {LINE}; padding: 6px 12px; }}
QPushButton:hover {{ border-color: {PINK_SOFT}; color: {PINK_SOFT}; }}
QPushButton:pressed {{ background: {PINK_DEEP}; }}
QPushButton#primary {{ background: {PINK}; border-color: {PINK}; color: {VOID}; font-weight: 700; }}
QPushButton#primary:hover {{ background: {PINK_SOFT}; border-color: {PINK_SOFT}; color: {VOID}; }}
QPushButton#primary:checked {{ background: transparent; border-color: {GHOST}; color: {GHOST}; font-weight: 500; }}

QCheckBox {{ spacing: 10px; background: transparent; }}
QCheckBox:unchecked {{ color: {GHOST}; }}
QCheckBox::indicator {{ width: 12px; height: 12px; border: 1px solid {GHOST}; background: transparent; }}
QCheckBox::indicator:hover {{ border-color: {PINK_SOFT}; }}
QCheckBox::indicator:checked {{ background: {PINK}; border-color: {PINK}; }}

QComboBox, QSpinBox, QLineEdit {{ background: {VOID}; border: 1px solid {LINE}; padding: 4px 8px; min-height: 20px; }}
QComboBox:hover, QSpinBox:hover, QLineEdit:hover {{ border-color: {PINK_SOFT}; }}
QComboBox:focus, QSpinBox:focus, QLineEdit:focus {{ border-color: {PINK}; }}
QComboBox::drop-down {{ border: 0; width: 22px; }}
QComboBox::down-arrow {{ image: url("{(ASSETS / 'chevron-down.png').as_posix()}"); width: 10px; height: 6px; }}
QComboBox::down-arrow:hover {{ image: url("{(ASSETS / 'chevron-down-hover.png').as_posix()}"); }}
QComboBox QAbstractItemView {{ background: {PANEL}; border: 1px solid {LINE};
    selection-background-color: {PINK_DEEP}; selection-color: {PINK_SOFT}; outline: 0; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: 0; }}

QSlider::groove:horizontal {{ height: 4px; background: {LINE}; }}
QSlider::sub-page:horizontal {{ background: {PINK}; }}
QSlider::handle:horizontal {{ width: 10px; height: 14px; margin: -5px 0; background: {TEXT}; }}
QSlider::handle:horizontal:hover {{ background: {PINK_SOFT}; }}

QScrollArea {{ border: 0; background: transparent; }}
QScrollBar:vertical {{ width: 6px; background: transparent; }}
QScrollBar::handle:vertical {{ background: {LINE}; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {GHOST}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}

QMenu {{ background: {PANEL}; border: 1px solid {LINE}; padding: 4px 0; }}
QMenu::item {{ padding: 6px 18px; background: transparent; }}
QMenu::item:selected {{ background: {PINK_DEEP}; color: {PINK_SOFT}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 0; }}
QMenu::indicator:checked {{ background: {PINK}; width: 8px; height: 8px; margin-left: 6px; }}
"""


def apply(app: QApplication) -> None:
    """Apply the identity to the whole application (idempotent)."""
    if app.property("beta_blocker_theme"):
        return
    load_fonts()
    app.setStyle("Fusion")
    pal = QPalette()
    for role, color in (
        (QPalette.ColorRole.Window, VOID), (QPalette.ColorRole.WindowText, TEXT),
        (QPalette.ColorRole.Base, VOID), (QPalette.ColorRole.AlternateBase, PANEL),
        (QPalette.ColorRole.Text, TEXT), (QPalette.ColorRole.Button, PANEL),
        (QPalette.ColorRole.ButtonText, TEXT), (QPalette.ColorRole.Highlight, PINK),
        (QPalette.ColorRole.HighlightedText, VOID), (QPalette.ColorRole.PlaceholderText, GHOST),
        (QPalette.ColorRole.ToolTipBase, PANEL), (QPalette.ColorRole.ToolTipText, TEXT),
        (QPalette.ColorRole.Link, PINK_SOFT),
    ):
        pal.setColor(role, QColor(color))
    app.setPalette(pal)
    app.setFont(font(MONO, 13))
    app.setStyleSheet(STYLESHEET)
    app.setWindowIcon(app_icon())
    app.setProperty("beta_blocker_theme", True)


def ensure_applied() -> None:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        apply(app)


# ---------------------------------------------------------------------- icons


def tray_pixmap(size: int, paused: bool) -> QPixmap:
    """Pixel-art β on black; the pink bar disappears when paused."""
    grid = 16
    img = QImage(grid, grid, QImage.Format.Format_ARGB32)
    img.fill(QColor(VOID))
    ink = QColor(GHOST if paused else TEXT)
    p = QPainter(img)
    for y, row in enumerate(BETA_BITMAP):
        for x, on in enumerate(row):
            if on:
                p.fillRect(x + 2, y + 2, 1, 1, ink)
    if not paused:
        p.fillRect(1, 7, 14, 3, QColor(PINK))
    p.end()
    return QPixmap.fromImage(img.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                        Qt.TransformationMode.FastTransformation))


def tray_icon(paused: bool = False) -> QIcon:
    icon = QIcon()
    for size in (16, 22, 24, 32, 48, 64):
        icon.addPixmap(tray_pixmap(size, paused))
    return icon


def render_mark(size: int) -> QImage:
    """The main mark: β crossed by the pink censor bar, with two glitch fragments."""
    load_fonts()
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(QColor(VOID))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    p.setPen(QColor(TEXT))
    p.setFont(font(DISPLAY, int(size * 0.82), QFont.Weight.Bold))
    p.drawText(QRectF(0, -size * 0.04, size, size), Qt.AlignmentFlag.AlignCenter, "β")
    pink = QColor(PINK)
    u = size / 96
    p.fillRect(QRectF(8 * u, 40 * u, 80 * u, 13 * u), pink)
    p.fillRect(QRectF(12 * u, 37 * u, 14 * u, 3 * u), pink)
    p.fillRect(QRectF(70 * u, 53 * u, 12 * u, 3 * u), pink)
    p.end()
    return img


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(tray_pixmap(size, False) if size <= 24 else QPixmap.fromImage(render_mark(size)))
    return icon
