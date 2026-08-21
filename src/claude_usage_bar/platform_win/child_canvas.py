"""A raw Win32 window used purely as a canvas for Qt-rendered images.

Why this exists, in short: a Qt window re-parented into `Shell_TrayWnd` is
visible but never repaints (Qt stops considering it exposed after a
cross-process SetParent), while a plain top-most Qt window repaints fine but
Windows 11 draws the taskbar over it. Both were measured, both fail.

So the window is ours and the pixels are Qt's. This class owns an HWND and
blits a QImage into it on WM_PAINT; everything above it still draws with
QPainter, so the bars, fonts and antialiasing are unchanged.

Both shapes are WS_EX_LAYERED. That flag is not decoration on the child: a plain
GDI child of the taskbar reaches z-order 0 among its siblings and still never
appears, because `Windows.UI.Composition.DesktopWindowContentBridge` composites
over it. `tools/spike_embed.py` builds both variants and reads the screen back
to prove it.

  child     WS_CHILD of the taskbar, painted in WM_PAINT. Layered here means
            SetLayeredWindowAttributes at full opacity - UpdateLayeredWindow
            rejects child windows - so it cannot blend with the taskbar and the
            caller supplies a background colour sampled from the taskbar itself.
  top-level WS_POPUP for floating mode, drawn through UpdateLayeredWindow,
            which does give real per-pixel alpha.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes

from PySide6.QtCore import QObject, QPoint, Signal
from PySide6.QtGui import QImage

from ._win import (
    HWND_TOP,
    HWND_TOPMOST,
    SWP_NOACTIVATE,
    SWP_NOMOVE,
    SWP_NOSIZE,
    SWP_SHOWWINDOW,
    WS_CHILD,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST,
    WS_POPUP,
    WS_VISIBLE,
    gdi32,
    kernel32,
    user32,
)

log = logging.getLogger(__name__)

WM_DESTROY = 0x0002
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_MOUSEMOVE = 0x0200
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_MOUSELEAVE = 0x02A3

TME_LEAVE = 0x00000002

SRCCOPY = 0x00CC0020
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
ULW_ALPHA = 0x00000002
LWA_ALPHA = 0x00000002

BI_RGB = 0
DIB_RGB_COLORS = 0

WINDOW_CLASS = "ClaudeUsageBarCanvas"


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wintypes.HDC),
        ("fErase", wintypes.BOOL),
        ("rcPaint", wintypes.RECT),
        ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL),
        ("rgbReserved", ctypes.c_byte * 32),
    ]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("hwndTrack", wintypes.HWND),
        ("dwHoverTime", wintypes.DWORD),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_longlong, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class WNDCLASSEX(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


user32.DefWindowProcW.restype = ctypes.c_longlong
user32.DefWindowProcW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
user32.SetLayeredWindowAttributes.argtypes = [
    wintypes.HWND, wintypes.COLORREF, ctypes.c_byte, wintypes.DWORD
]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]

IDC_HAND = 32649


def _loword(value: int) -> int:
    return ctypes.c_short(value & 0xFFFF).value


def _hiword(value: int) -> int:
    return ctypes.c_short((value >> 16) & 0xFFFF).value


class ChildCanvas(QObject):
    """One HWND, painted from a QImage. Emits plain Qt signals for the mouse."""

    entered = Signal()
    left = Signal()
    clicked = Signal()
    right_clicked = Signal(QPoint)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.hwnd = 0
        self._image: QImage | None = None
        self._toplevel = False
        self._tracking = False
        self._class_registered = False
        self._hinstance = kernel32.GetModuleHandleW(None)
        # The WNDPROC thunk must outlive the window or Windows calls into freed
        # memory the next time a message arrives.
        self._wndproc = WNDPROC(self._handle_message)

    # ------------------------------------------------------------------ window

    def _register_class(self) -> None:
        if self._class_registered:
            return
        wc = WNDCLASSEX()
        wc.cbSize = ctypes.sizeof(WNDCLASSEX)
        wc.style = 0
        wc.lpfnWndProc = self._wndproc
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = self._hinstance
        wc.hIcon = None
        wc.hCursor = user32.LoadCursorW(
            None, ctypes.cast(IDC_HAND, wintypes.LPCWSTR)  # MAKEINTRESOURCE
        )
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = WINDOW_CLASS
        wc.hIconSm = None
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            error = ctypes.get_last_error()
            if error != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                raise OSError(f"RegisterClassExW failed: {error}")
        self._class_registered = True

    def create(self, parent_hwnd: int | None, x: int, y: int, width: int, height: int) -> int:
        """Create as a taskbar child when `parent_hwnd` is given, else layered popup."""
        self.destroy()
        self._register_class()
        self._toplevel = parent_hwnd is None

        if self._toplevel:
            style = WS_POPUP | WS_VISIBLE
            ex_style = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
        else:
            # WS_EX_LAYERED is what makes a taskbar child visible at all: a plain
            # GDI child is composited *under* the taskbar's DirectComposition
            # content bridge and never appears, however high its z-order.
            # Measured on Windows 11 26200; the striped spike window proved it.
            style = WS_CHILD | WS_VISIBLE
            ex_style = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE

        self.hwnd = user32.CreateWindowExW(
            ex_style, WINDOW_CLASS, "Claude Usage Bar", style,
            x, y, width, height,
            parent_hwnd or None, None, self._hinstance, None,
        )
        if not self.hwnd:
            raise OSError(f"CreateWindowExW failed: {ctypes.get_last_error()}")
        if not self._toplevel:
            # UpdateLayeredWindow rejects child windows, so the child path uses
            # a fully opaque layered window and paints normally in WM_PAINT.
            user32.SetLayeredWindowAttributes(self.hwnd, 0, 255, LWA_ALPHA)
        log.debug("canvas hwnd=%s toplevel=%s", self.hwnd, self._toplevel)
        return self.hwnd

    def destroy(self) -> None:
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = 0
        self._tracking = False

    def set_visible(self, visible: bool) -> None:
        if self.hwnd:
            user32.ShowWindow(self.hwnd, 5 if visible else 0)  # SW_SHOW / SW_HIDE

    def is_visible(self) -> bool:
        return bool(self.hwnd and user32.IsWindowVisible(self.hwnd))

    def set_geometry(self, x: int, y: int, width: int, height: int) -> None:
        if not self.hwnd:
            return
        user32.SetWindowPos(
            self.hwnd, HWND_TOPMOST if self._toplevel else HWND_TOP,
            x, y, width, height, SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )
        if self._toplevel:
            # A layered top-level window keeps its old bitmap across a move.
            self._paint_layered()

    def raise_to_top(self) -> None:
        if not self.hwnd:
            return
        user32.SetWindowPos(
            self.hwnd, HWND_TOPMOST if self._toplevel else HWND_TOP,
            0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )

    # ----------------------------------------------------------------- painting

    def set_image(self, image: QImage) -> None:
        """Hand over the next frame. Repaints immediately."""
        self._image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        if not self.hwnd:
            return
        if self._toplevel:
            self._paint_layered()
        else:
            user32.InvalidateRect(self.hwnd, None, False)
            user32.UpdateWindow(self.hwnd)

    def _make_dib(self, hdc: int, image: QImage) -> tuple[int, int]:
        """Copy the QImage into a top-down 32-bit DIB section."""
        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth = image.width()
        info.bmiHeader.biHeight = -image.height()  # negative == top-down
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = BI_RGB

        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(
            hdc, ctypes.byref(info), DIB_RGB_COLORS, ctypes.byref(bits), None, 0
        )
        if not bitmap:
            return 0, 0
        # PySide6 hands back a memoryview, not an address, so wrap it in a
        # ctypes buffer rather than copying the frame through a bytes object.
        size = image.sizeInBytes()
        source = (ctypes.c_char * size).from_buffer(image.bits())
        ctypes.memmove(bits, source, size)
        return bitmap, size

    def _paint_layered(self) -> None:
        image = self._image
        if image is None:
            return
        screen_dc = user32.GetDC(None)
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        bitmap, _ = self._make_dib(screen_dc, image)
        if not bitmap:
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(None, screen_dc)
            return
        old = gdi32.SelectObject(mem_dc, bitmap)

        rect = wintypes.RECT()
        user32.GetWindowRect(self.hwnd, ctypes.byref(rect))
        size = SIZE(image.width(), image.height())
        source = POINT(0, 0)
        position = POINT(rect.left, rect.top)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)

        user32.UpdateLayeredWindow(
            self.hwnd, screen_dc, ctypes.byref(position), ctypes.byref(size),
            mem_dc, ctypes.byref(source), 0, ctypes.byref(blend), ULW_ALPHA,
        )

        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, screen_dc)

    def _paint_child(self) -> None:
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(self.hwnd, ctypes.byref(ps))
        try:
            image = self._image
            if image is None:
                return
            mem_dc = gdi32.CreateCompatibleDC(hdc)
            bitmap, _ = self._make_dib(hdc, image)
            if bitmap:
                old = gdi32.SelectObject(mem_dc, bitmap)
                gdi32.BitBlt(hdc, 0, 0, image.width(), image.height(),
                             mem_dc, 0, 0, SRCCOPY)
                gdi32.SelectObject(mem_dc, old)
                gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(mem_dc)
        finally:
            # EndPaint validates the update region. Skipping it on an error
            # would leave the region dirty and spin WM_PAINT forever.
            user32.EndPaint(self.hwnd, ctypes.byref(ps))

    # ------------------------------------------------------------------ events

    def _track_mouse(self) -> None:
        if self._tracking:
            return
        event = TRACKMOUSEEVENT()
        event.cbSize = ctypes.sizeof(TRACKMOUSEEVENT)
        event.dwFlags = TME_LEAVE
        event.hwndTrack = self.hwnd
        event.dwHoverTime = 0
        if user32.TrackMouseEvent(ctypes.byref(event)):
            self._tracking = True
            self.entered.emit()

    def _handle_message(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_PAINT:
                self._paint_child()
                return 0
            if msg == WM_ERASEBKGND:
                return 1  # we paint every pixel; skip the flicker
            if msg == WM_MOUSEMOVE:
                self._track_mouse()
                return 0
            if msg == WM_MOUSELEAVE:
                self._tracking = False
                self.left.emit()
                return 0
            if msg == WM_LBUTTONUP:
                self.clicked.emit()
                return 0
            if msg == WM_RBUTTONUP:
                point = POINT(_loword(lparam), _hiword(lparam))
                user32.ClientToScreen(hwnd, ctypes.byref(point))
                self.right_clicked.emit(QPoint(point.x, point.y))
                return 0
            if msg == WM_DESTROY:
                self.hwnd = 0
                return 0
        except Exception:  # noqa: BLE001 - never let Python raise into Windows
            log.exception("could not handle a canvas message (msg=%s)", msg)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def sample_taskbar_color(x: int, y: int) -> tuple[int, int, int] | None:
    """Read one screen pixel, used to match the taskbar's own background.

    A GDI child cannot blend with the taskbar's composited content, so the bar
    paints an opaque background in exactly this colour instead.
    """
    dc = user32.GetDC(None)
    try:
        value = gdi32.GetPixel(dc, x, y)
    finally:
        user32.ReleaseDC(None, dc)
    if value == 0xFFFFFFFF:  # CLR_INVALID
        return None
    return value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF
