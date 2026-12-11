"""Settings window: what to censor, how it looks, and detection tuning. Edits apply live."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING

import cv2
import numpy as np
from PySide6.QtCore import QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from censor_core import DEFAULT_CENSOR_CLASSES

from . import __version__, theme
from .config import CLASS_GROUPS, EXPOSED_CLASSES, SHAPES, STYLE_KINDS, Settings
from .styles import is_animated, make_patch, needs_content, paint_region, shape_region

if TYPE_CHECKING:
    from .capture import Monitor

STYLE_NAMES = {
    "redact": "Redact bar",
    "mosaic": "Pink mosaic",
    "scanline": "Scanline blur",
    "glitch": "Glitch",
    "ascii": "ASCII",
    "stamp": "β Stamp",
}
SHAPE_NAMES = {"rect": "Square", "rounded": "Rounded", "ellipse": "Oval"}
STAMP_PRESETS = ["BLOCKED", "REDACTED", "CENSORED", "NOPE", "NSFW"]


def threshold_to_sensitivity(t: float) -> int:
    return int(round((0.55 - t) / 0.004))


def sensitivity_to_threshold(v: int) -> float:
    return round(0.55 - v * 0.004, 3)


def _sample_scene(w: int, h: int) -> np.ndarray:
    """A soft synthetic picture used to preview content-based styles."""
    t = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    top = np.array([214, 170, 92], np.float32)      # BGR: muted blue
    bottom = np.array([150, 186, 246], np.float32)  # BGR: peach
    img = np.broadcast_to(top * (1 - t) + bottom * t, (h, w, 3)).copy()
    for cx, cy, r, color in ((0.30, 0.62, 0.30, (95, 160, 240)),
                             (0.62, 0.55, 0.34, (150, 110, 225)),
                             (0.50, 0.34, 0.16, (235, 240, 250)),
                             (0.82, 0.80, 0.22, (120, 200, 140))):
        cv2.circle(img, (int(cx * w), int(cy * h)), int(r * h), color, -1, cv2.LINE_AA)
    img = cv2.GaussianBlur(img, (0, 0), 2.0)
    # Fine detail so mosaic and blur visibly change the picture.
    for y in range(14, h, 22):
        for x in range(14 + (y // 22 % 2) * 11, w, 22):
            cv2.circle(img, (x, y), 4, (250, 250, 250), -1, cv2.LINE_AA)
    noise = np.random.default_rng(7).normal(0, 6, img.shape).astype(np.float32)
    return np.clip(img + noise, 0, 255).astype(np.uint8)


class StylePreview(QWidget):
    """Shows the current style applied to a sample picture."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(QSize(260, 150))
        self._scene = _sample_scene(520, 300)
        rgb = np.ascontiguousarray(cv2.cvtColor(self._scene, cv2.COLOR_BGR2RGB))
        self._scene_img = QImage(rgb.data, 520, 300, 3 * 520, QImage.Format.Format_RGB888).copy()
        self._style = None
        self._patch = None
        self._tick = 0
        self._timer = QTimer(self, interval=90)
        self._timer.timeout.connect(self._animate)

    def set_style(self, style) -> None:
        self._style = copy.deepcopy(style)
        self._render()
        if is_animated(self._style):
            self._timer.start()
        else:
            self._timer.stop()

    def _render(self) -> None:
        x, y, w, h = self._area_in_scene()
        self._patch = make_patch(self._scene[y : y + h, x : x + w], self._style, t=self._tick / 12)
        self.update()

    def _animate(self) -> None:
        if self.isVisible():
            self._tick += 1
            self._render()

    def _area_in_scene(self) -> tuple[int, int, int, int]:
        return 150, 60, 220, 180

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        target = self.rect()
        p.drawImage(target, self._scene_img)
        if self._style is None:
            return
        sx, sy = target.width() / 520, target.height() / 300
        x, y, w, h = self._area_in_scene()
        area = QRect(int(x * sx), int(y * sy), int(w * sx), int(h * sy))
        p.setClipRegion(shape_region(area, self._style.shape))
        paint_region(p, area, self._style, self._patch)
        p.setClipping(False)
        p.setPen(QColor(theme.LINE))
        p.drawRect(target.adjusted(0, 0, -1, -1))


class ColorButton(QPushButton):
    color_changed = Signal(str)

    def __init__(self, color: str):
        super().__init__()
        self.setFixedSize(44, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self._pick)
        self.set_color(color)

    def set_color(self, color: str) -> None:
        self._color = color
        self.setStyleSheet(
            f"QPushButton {{ background: {color}; border: 1px solid {theme.LINE}; }}"
            f"QPushButton:hover {{ border-color: {theme.PINK_SOFT}; }}"
        )

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self._color), self, "Pick a color")
        if c.isValid():
            self.set_color(c.name())
            self.color_changed.emit(c.name())


class SettingsWindow(QWidget):
    settings_changed = Signal(object)  # Settings
    quit_requested = Signal()

    def __init__(self, settings: Settings, monitors: "list[Monitor] | None", quit_on_close: bool,
                 info: str = ""):
        """`monitors=None` selects proxy mode: no monitor/rate options, proxy options instead."""
        super().__init__()
        theme.ensure_applied()
        self.setWindowTitle("Beta Blocker")
        self.setWindowIcon(theme.app_icon())
        self.setMinimumWidth(780)
        self._settings = copy.deepcopy(settings)
        self._quit_on_close = quit_on_close
        self._proxy_mode = monitors is None
        self._info = info
        self._loading = True

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(QPixmap.fromImage(theme.render_mark(64)).scaled(
            30, 30, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        wordmark = QLabel(f'beta<span style="color:{theme.PINK}">_</span>blocker')
        wordmark.setObjectName("wordmark")
        version = QLabel(f"v{__version__}")
        version.setObjectName("dim")
        self._pill = QLabel("ARMED")
        self._pill.setObjectName("pill")
        self._pause = QPushButton()
        self._pause.setObjectName("primary")
        self._pause.setCheckable(True)
        self._pause.setMinimumWidth(110)
        self._pause.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pause.toggled.connect(self._on_pause)
        header.addWidget(mark)
        header.addWidget(wordmark)
        header.addWidget(version, 0, Qt.AlignmentFlag.AlignBottom)
        header.addStretch(1)
        header.addWidget(self._pill)
        self._enabled = QCheckBox("Proxy on")
        self._enabled.setToolTip("Off: web traffic is no longer routed through the proxy at all.")
        self._enabled.toggled.connect(self._on_enabled)
        self._screen = QCheckBox("Screen")
        self._screen.setToolTip("Also cover nudity directly on the screen (overlay), in any program.")
        self._screen.toggled.connect(self._on_screen)
        if self._proxy_mode:
            header.addWidget(self._enabled)
            header.addWidget(self._screen)
        header.addWidget(self._pause)
        root.addLayout(header)
        if info:
            note = QLabel(info)
            note.setObjectName("hint")
            note.setWordWrap(True)
            note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            root.addWidget(note)

        columns = QHBoxLayout()
        columns.setSpacing(14)
        columns.addWidget(self._build_classes(), 1)
        right = QVBoxLayout()
        right.setSpacing(12)
        right.addWidget(self._build_style())
        right.addWidget(self._build_detection(monitors))
        right.addStretch(1)
        columns.addLayout(right, 1)
        root.addLayout(columns, 1)

        footer = QHBoxLayout()
        self._status = QLabel()
        self._status.setObjectName("hint")
        quit_btn = QPushButton("Quit")
        quit_btn.clicked.connect(self.quit_requested.emit)
        footer.addWidget(self._status, 1)
        footer.addWidget(quit_btn)
        root.addLayout(footer)

        self._load_into_widgets()
        self._loading = False

    # ------------------------------------------------------------------ sections

    @staticmethod
    def _section(title: str) -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("panel")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(14, 12, 14, 14)
        lay.setSpacing(10)
        label = QLabel(f"// {title}")
        label.setObjectName("section")
        lay.addWidget(label)
        return frame, lay

    def _build_classes(self) -> QWidget:
        box, outer = self._section("What to censor")

        presets = QHBoxLayout()
        presets.setSpacing(6)
        for text, classes in (
            ("Explicit only", DEFAULT_CENSOR_CLASSES),
            ("All exposed", EXPOSED_CLASSES),
            ("None", frozenset()),
        ):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, c=classes: self._set_classes(c))
            presets.addWidget(b)
        presets.addStretch(1)
        outer.addLayout(presets)

        inner = QWidget()
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 4, 0, 0)
        self._class_boxes: dict[str, QCheckBox] = {}
        for group, items in CLASS_GROUPS:
            label = QLabel(group.upper())
            label.setObjectName("group")
            col.addWidget(label)
            grid = QGridLayout()
            grid.setHorizontalSpacing(16)
            for i, (key, name) in enumerate(items):
                cb = QCheckBox(name)
                cb.toggled.connect(self._on_classes)
                self._class_boxes[key] = cb
                grid.addWidget(cb, i // 2, i % 2)
            col.addLayout(grid)
        col.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidget(inner)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll, 1)
        return box

    def _build_style(self) -> QWidget:
        box, lay = self._section("Style")
        self._preview = StylePreview()
        lay.addWidget(self._preview)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self._kind = QComboBox()
        for k in STYLE_KINDS:
            self._kind.addItem(STYLE_NAMES[k], k)
        self._kind.currentIndexChanged.connect(self._on_style)
        form.addRow("Style", self._kind)

        self._shape = QComboBox()
        for s in SHAPES:
            self._shape.addItem(SHAPE_NAMES[s], s)
        self._shape.currentIndexChanged.connect(self._on_style)
        form.addRow("Shape", self._shape)

        colors = QHBoxLayout()
        self._color = ColorButton(self._settings.style.color)
        self._color2 = ColorButton(self._settings.style.color2)
        self._color.color_changed.connect(self._on_style)
        self._color2.color_changed.connect(self._on_style)
        colors.addWidget(self._color)
        colors.addWidget(self._color2)
        colors.addStretch(1)
        self._colors_row = QWidget()
        self._colors_row.setLayout(colors)
        colors.setContentsMargins(0, 0, 0, 0)
        form.addRow("Colors", self._colors_row)

        self._block = QSlider(Qt.Orientation.Horizontal)
        self._block.setRange(6, 48)
        self._block.valueChanged.connect(self._on_style)
        form.addRow("Strength", self._block)

        self._sticker = QComboBox()
        self._sticker.setEditable(True)
        self._sticker.addItems(STAMP_PRESETS)
        self._sticker.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._sticker.lineEdit().setMaxLength(16)
        self._sticker.currentTextChanged.connect(self._on_style)
        form.addRow("Text", self._sticker)

        self._form = form
        lay.addLayout(form)
        return box

    def _build_detection(self, monitors: "list[Monitor] | None") -> QWidget:
        box, lay = self._section("Detection")
        form = QFormLayout()
        lay.addLayout(form)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        sens = QHBoxLayout()
        self._sensitivity = QSlider(Qt.Orientation.Horizontal)
        self._sensitivity.setRange(0, 100)
        self._sensitivity.valueChanged.connect(self._on_detection)
        for text, stretch in (("strict", 0), (None, 1), ("loose", 0)):
            if text is None:
                sens.addWidget(self._sensitivity, 1)
            else:
                lbl = QLabel(text)
                lbl.setObjectName("dim")
                sens.addWidget(lbl, stretch)
        self._sensitivity.setToolTip("Left: fewer false alarms. Right: catch more.")
        form.addRow("Sensitivity", sens)

        self._fps = QSpinBox()
        self._fps.setRange(1, 15)
        self._fps.setSuffix(" scans/s")
        self._fps.valueChanged.connect(self._on_detection)
        if not self._proxy_mode:
            form.addRow("Detection rate", self._fps)

        self._padding = QSlider(Qt.Orientation.Horizontal)
        self._padding.setRange(0, 50)
        self._padding.valueChanged.connect(self._on_detection)
        form.addRow("Margin", self._padding)

        mons = QVBoxLayout()
        self._monitor_boxes: dict[int, QCheckBox] = {}
        if self._proxy_mode:
            self._fail_open = QCheckBox("Let media through when it cannot be analyzed")
            self._fail_open.setToolTip("Off (default): such pictures and videos are blocked.")
            self._fail_open.toggled.connect(self._on_detection)
            form.addRow("Errors", self._fail_open)
            self._video = QCheckBox("Censor videos and GIFs (slower: the whole file is processed first)")
            self._video.toggled.connect(self._on_detection)
            form.addRow("Video", self._video)
        for m in monitors or []:
            cb = QCheckBox(f"{m.index}: {m.name or 'Monitor'} ({m.width}×{m.height})")
            cb.toggled.connect(self._on_detection)
            self._monitor_boxes[m.index] = cb
            mons.addWidget(cb)
        if not self._proxy_mode:
            form.addRow("Monitors", mons)
        return box

    # ------------------------------------------------------------------ state <-> widgets

    def _load_into_widgets(self) -> None:
        s = self._settings
        for key, cb in self._class_boxes.items():
            cb.setChecked(key in s.classes)
        self._kind.setCurrentIndex(STYLE_KINDS.index(s.style.kind))
        self._shape.setCurrentIndex(SHAPES.index(s.style.shape))
        self._color.set_color(s.style.color)
        self._color2.set_color(s.style.color2)
        self._block.setValue(int(s.style.block_size))
        self._sticker.setCurrentText(s.style.sticker)
        self._sensitivity.setValue(threshold_to_sensitivity(s.score_threshold))
        self._fps.setValue(int(round(s.fps)))
        self._padding.setValue(int(round(s.padding * 100)))
        for idx, cb in self._monitor_boxes.items():
            cb.setChecked(not s.monitors or idx in s.monitors)
        if self._proxy_mode:
            self._fail_open.setChecked(s.fail_open)
            self._video.setChecked(s.censor_video)
        self._pause.setChecked(s.paused)
        self._pause.setText("Resume" if s.paused else "Pause")
        self._enabled.setChecked(s.proxy_enabled)
        self._screen.setChecked(s.screen_enabled)
        self._refresh_style_widgets()
        self._refresh_status()

    def _set_classes(self, classes) -> None:
        self._loading = True
        for key, cb in self._class_boxes.items():
            cb.setChecked(key in classes)
        self._loading = False
        self._on_classes()

    def _on_classes(self) -> None:
        if self._loading:
            return
        self._settings.classes = frozenset(k for k, cb in self._class_boxes.items() if cb.isChecked())
        self._emit()

    def _on_style(self, *_) -> None:
        if self._loading:
            return
        st = self._settings.style
        st.kind = self._kind.currentData()
        st.shape = self._shape.currentData()
        st.color = self._color._color
        st.color2 = self._color2._color
        st.block_size = self._block.value()
        st.sticker = self._sticker.currentText()
        self._refresh_style_widgets()
        self._emit()

    def _on_detection(self, *_) -> None:
        if self._loading:
            return
        s = self._settings
        s.score_threshold = sensitivity_to_threshold(self._sensitivity.value())
        s.fps = float(self._fps.value())
        s.padding = self._padding.value() / 100
        if self._proxy_mode:
            s.fail_open = self._fail_open.isChecked()
            s.censor_video = self._video.isChecked()
        else:
            chosen = [i for i, cb in self._monitor_boxes.items() if cb.isChecked()]
            s.monitors = None if len(chosen) == len(self._monitor_boxes) else chosen
        self._emit()

    def _on_enabled(self, on: bool) -> None:
        if self._loading:
            return
        self._settings.proxy_enabled = on
        self._emit()

    def _on_screen(self, on: bool) -> None:
        if self._loading:
            return
        self._settings.screen_enabled = on
        self._emit()

    def set_screen(self, on: bool) -> None:
        if self._screen.isChecked() != on:
            self._screen.setChecked(on)

    def set_enabled(self, on: bool) -> None:
        """Sync with the tray toggle."""
        if self._enabled.isChecked() != on:
            self._enabled.setChecked(on)

    def _on_pause(self, paused: bool) -> None:
        self._pause.setText("Resume" if paused else "Pause")
        if self._loading:
            return
        self._settings.paused = paused
        self._emit()

    def _refresh_style_widgets(self) -> None:
        kind = self._settings.style.kind
        self._form.setRowVisible(self._block, needs_content(self._settings.style))
        self._form.setRowVisible(self._sticker, kind == "stamp")
        # Base color only matters for the solid styles; the accent tints every style.
        self._color.setVisible(kind in ("redact", "stamp"))
        self._color.setToolTip("Base color")
        self._color2.setToolTip("Accent color")
        self._preview.set_style(self._settings.style)

    def _refresh_status(self) -> None:
        s = self._settings
        n = len(s.classes)
        where = "in transit" if self._proxy_mode else (
            f"on {len(s.monitors) if s.monitors else len(self._monitor_boxes)} monitor"
            f"{'' if (len(s.monitors) if s.monitors else len(self._monitor_boxes)) == 1 else 's'}")
        if self._proxy_mode and not s.proxy_enabled and not s.screen_enabled:
            state, text = "idle", "Everything is off. Turn on the proxy or the screen overlay."
        elif self._proxy_mode and not s.proxy_enabled:
            state, text = "armed", f"Covering {n} part{'s' if n != 1 else ''} on screen only. Saved."
        elif s.paused:
            state, text = "paused", "Paused. Nothing is covered."
        elif not s.classes:
            state, text = "idle", "Nothing selected to censor."
        elif not self._proxy_mode and s.monitors == []:
            state, text = "idle", "No monitor selected."
        else:
            state, text = "armed", f"Covering {n} part{'s' if n != 1 else ''} {where}. Saved."
        self._status.setText(text)
        self._pill.setText({"armed": "ARMED", "paused": "PAUSED", "idle": "IDLE"}[state])
        self._pill.setProperty("state", state)
        self._pill.style().unpolish(self._pill)
        self._pill.style().polish(self._pill)

    def _emit(self) -> None:
        self._refresh_status()
        self.settings_changed.emit(copy.deepcopy(self._settings))

    # ------------------------------------------------------------------ window

    def set_paused(self, paused: bool) -> None:
        """Sync with pause toggles coming from elsewhere (tray)."""
        if self._pause.isChecked() != paused:
            self._pause.setChecked(paused)

    def closeEvent(self, event) -> None:
        if self._quit_on_close:
            self.quit_requested.emit()
        event.ignore()
        self.hide()
