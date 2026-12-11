"""Recover the pixels hidden under our overlay on X11, using the Composite extension.

X11 has no way to leave a window out of a screen capture, so captures include our own
blocks and the detector cannot see the content it is covering. Composite keeps an
off-screen pixmap of every top-level window; reading the windows *below* the overlay
from those pixmaps rebuilds what the screen would show without it.

Only the covered rectangles are rebuilt, so the cost is small. Windows are redirected
with CompositeRedirectAutomatic, which is compatible with a running compositor (picom)
and invisible to the user when there is none.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import sys
from ctypes import POINTER, Structure, byref, c_char_p, c_int, c_uint, c_ulong, c_void_p

import numpy as np

log = logging.getLogger(__name__)

Rect = tuple[int, int, int, int]

_ZPIXMAP = 2
_IS_VIEWABLE = 2
_REDIRECT_AUTOMATIC = 0
_ALL_PLANES = c_ulong(~0 & 0xFFFFFFFFFFFFFFFF)


class _XWindowAttributes(Structure):
    _fields_ = [
        ("x", c_int), ("y", c_int), ("width", c_int), ("height", c_int),
        ("border_width", c_int), ("depth", c_int), ("visual", c_void_p), ("root", c_ulong),
        ("class_", c_int), ("bit_gravity", c_int), ("win_gravity", c_int), ("backing_store", c_int),
        ("backing_planes", c_ulong), ("backing_pixel", c_ulong), ("save_under", c_int),
        ("colormap", c_ulong), ("map_installed", c_int), ("map_state", c_int),
        ("all_event_masks", ctypes.c_long), ("your_event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long), ("override_redirect", c_int), ("screen", c_void_p),
    ]


class _XImage(Structure):
    _fields_ = [
        ("width", c_int), ("height", c_int), ("xoffset", c_int), ("format", c_int),
        ("data", c_void_p), ("byte_order", c_int), ("bitmap_unit", c_int),
        ("bitmap_bit_order", c_int), ("bitmap_pad", c_int), ("depth", c_int),
        ("bytes_per_line", c_int), ("bits_per_pixel", c_int),
    ]


_ERROR_HANDLER = ctypes.CFUNCTYPE(c_int, c_void_p, c_void_p)


@_ERROR_HANDLER
def _ignore_x_errors(display, event):
    # Windows can vanish between listing and reading them (BadWindow, BadMatch). The
    # default Xlib handler would exit the process; skipping the window is the right call.
    return 0


class X11Uncover:
    """Rebuilds covered screen areas from the windows underneath. Use from one thread."""

    def __init__(self, exclude: set[int]):
        self.available = False
        self._exclude = set(exclude)
        if not sys.platform.startswith("linux") or not os.environ.get("DISPLAY"):
            return
        try:
            self._x = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
            self._xc = ctypes.CDLL(ctypes.util.find_library("Xcomposite") or "libXcomposite.so.1")
        except OSError:
            log.info("libX11/libXcomposite not found; covered areas cannot be recovered")
            return
        self._declare()
        self._x.XSetErrorHandler(_ignore_x_errors)
        self._dpy = self._x.XOpenDisplay(None)
        if not self._dpy:
            return
        event_base, error_base = c_int(), c_int()
        if not self._xc.XCompositeQueryExtension(self._dpy, byref(event_base), byref(error_base)):
            log.info("X server has no Composite extension; covered areas cannot be recovered")
            return
        self._root = self._x.XDefaultRootWindow(self._dpy)
        self._xc.XCompositeRedirectSubwindows(self._dpy, self._root, _REDIRECT_AUTOMATIC)
        self._x.XSync(self._dpy, 0)
        self.available = True

    def _declare(self) -> None:
        x, xc = self._x, self._xc
        x.XOpenDisplay.argtypes, x.XOpenDisplay.restype = [c_char_p], c_void_p
        x.XSetErrorHandler.argtypes, x.XSetErrorHandler.restype = [_ERROR_HANDLER], c_void_p
        x.XDefaultRootWindow.argtypes, x.XDefaultRootWindow.restype = [c_void_p], c_ulong
        x.XQueryTree.argtypes = [c_void_p, c_ulong, POINTER(c_ulong), POINTER(c_ulong),
                                 POINTER(POINTER(c_ulong)), POINTER(c_uint)]
        x.XQueryTree.restype = c_int
        x.XGetWindowAttributes.argtypes = [c_void_p, c_ulong, POINTER(_XWindowAttributes)]
        x.XGetWindowAttributes.restype = c_int
        x.XGetImage.argtypes = [c_void_p, c_ulong, c_int, c_int, c_uint, c_uint, c_ulong, c_int]
        x.XGetImage.restype = POINTER(_XImage)
        x.XDestroyImage.argtypes, x.XDestroyImage.restype = [POINTER(_XImage)], c_int
        x.XFreePixmap.argtypes, x.XFreePixmap.restype = [c_void_p, c_ulong], c_int
        x.XFree.argtypes, x.XFree.restype = [c_void_p], c_int
        x.XSync.argtypes, x.XSync.restype = [c_void_p, c_int], c_int
        x.XCloseDisplay.argtypes, x.XCloseDisplay.restype = [c_void_p], c_int
        xc.XCompositeQueryExtension.argtypes = [c_void_p, POINTER(c_int), POINTER(c_int)]
        xc.XCompositeQueryExtension.restype = c_int
        xc.XCompositeRedirectSubwindows.argtypes = [c_void_p, c_ulong, c_int]
        xc.XCompositeRedirectSubwindows.restype = None
        xc.XCompositeNameWindowPixmap.argtypes = [c_void_p, c_ulong]
        xc.XCompositeNameWindowPixmap.restype = c_ulong

    def set_exclude(self, window_ids: set[int]) -> None:
        self._exclude = set(window_ids)

    def restore(self, frame_bgr: np.ndarray, origin: tuple[int, int], rects: list[Rect]) -> None:
        """Repaint `rects` (frame coordinates) of `frame_bgr` in place with the content of
        the windows below our overlay. `origin` is the frame's top-left in root coordinates."""
        if not self.available or not rects:
            return
        windows = self._stack()
        fh, fw = frame_bgr.shape[:2]
        ox, oy = origin
        for rx, ry, rw, rh in rects:
            x0, y0 = max(0, rx), max(0, ry)
            x1, y1 = min(fw, rx + rw), min(fh, ry + rh)
            if x1 <= x0 or y1 <= y0:
                continue
            gx0, gy0, gx1, gy1 = x0 + ox, y0 + oy, x1 + ox, y1 + oy
            for wid, wx, wy, ww, wh in windows:  # bottom to top: later windows paint over
                ix0, iy0 = max(gx0, wx), max(gy0, wy)
                ix1, iy1 = min(gx1, wx + ww), min(gy1, wy + wh)
                if ix1 <= ix0 or iy1 <= iy0:
                    continue
                pixels = self._read(wid, ix0 - wx, iy0 - wy, ix1 - ix0, iy1 - iy0)
                if pixels is not None:
                    frame_bgr[iy0 - oy : iy1 - oy, ix0 - ox : ix1 - ox] = pixels

    def close(self) -> None:
        if getattr(self, "_dpy", None):
            self._x.XCloseDisplay(self._dpy)
            self._dpy = None
        self.available = False

    # ------------------------------------------------------------------ internals

    def _stack(self) -> list[tuple[int, int, int, int, int]]:
        """Viewable top-level windows except ours, bottom to top: (id, x, y, w, h)."""
        root_ret, parent_ret = c_ulong(), c_ulong()
        children, count = POINTER(c_ulong)(), c_uint()
        if not self._x.XQueryTree(self._dpy, self._root, byref(root_ret), byref(parent_ret),
                                  byref(children), byref(count)):
            return []
        ids = [children[i] for i in range(count.value)]
        if children:
            self._x.XFree(children)
        out = []
        attrs = _XWindowAttributes()
        for wid in ids:
            if wid in self._exclude:
                continue
            if not self._x.XGetWindowAttributes(self._dpy, wid, byref(attrs)):
                continue
            if attrs.map_state != _IS_VIEWABLE or attrs.class_ != 1:  # 1 = InputOutput
                continue
            b = attrs.border_width
            out.append((wid, attrs.x, attrs.y, attrs.width + 2 * b, attrs.height + 2 * b))
        return out

    def _read(self, wid: int, x: int, y: int, w: int, h: int) -> np.ndarray | None:
        pixmap = self._xc.XCompositeNameWindowPixmap(self._dpy, wid)
        if not pixmap:
            return None
        try:
            img = self._x.XGetImage(self._dpy, pixmap, x, y, w, h, _ALL_PLANES, _ZPIXMAP)
            if not img:
                return None
            try:
                im = img.contents
                if im.bits_per_pixel != 32:
                    return None
                buf = ctypes.string_at(im.data, im.bytes_per_line * im.height)
                arr = np.frombuffer(buf, np.uint8).reshape(im.height, im.bytes_per_line // 4, 4)
                return arr[:, : im.width, :3].copy()  # BGRX -> BGR
            finally:
                self._x.XDestroyImage(img)
        finally:
            self._x.XFreePixmap(self._dpy, pixmap)
