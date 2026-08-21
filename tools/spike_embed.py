"""Phase 0 spike: can a window be embedded in the Windows 11 taskbar and
actually be *seen*?

The first version of this spike measured z-order only and reported EMBED OK.
That was a false positive: a plain GDI child of Shell_TrayWnd reaches z-order 0
among its siblings and still never appears, because the taskbar's
`Windows.UI.Composition.DesktopWindowContentBridge` composites over every
ordinary child window. Nothing but reading the pixels back off the screen
proves visibility, so that is what this now does.

It builds the same child window twice - once plain, once WS_EX_LAYERED - paints
a solid probe colour, and samples the screen inside each window's rect.

Run:  python tools/spike_embed.py
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

try:
    ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
except Exception:
    user32.SetProcessDPIAware()

WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000

SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
HWND_TOP = 0

GW_HWNDNEXT = 2
GW_CHILD = 5

WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_DESTROY = 0x0002
WM_NCHITTEST = 0x0084
HTTRANSPARENT = -1

LWA_ALPHA = 0x00000002

BAR_W, BAR_H = 240, 40
PROBE_BGR = 0x00D02020  # a blue no taskbar theme uses, in GDI's BGR order
PROBE_RGB = (0x20, 0x20, 0xD0)
SETTLE_SECONDS = 1.5


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wintypes.HDC),
        ("fErase", wintypes.BOOL),
        ("rcPaint", wintypes.RECT),
        ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL),
        ("rgbReserved", ctypes.c_byte * 32),
    ]


WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_longlong, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)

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
user32.SetLayeredWindowAttributes.argtypes = [
    wintypes.HWND, wintypes.COLORREF, ctypes.c_byte, wintypes.DWORD
]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.BeginPaint.restype = wintypes.HDC
user32.BeginPaint.argtypes = [wintypes.HWND, wintypes.LPVOID]
user32.EndPaint.argtypes = [wintypes.HWND, wintypes.LPVOID]
gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
user32.FillRect.argtypes = [wintypes.HDC, wintypes.LPVOID, wintypes.HBRUSH]
gdi32.GetPixel.restype = wintypes.DWORD
gdi32.GetPixel.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]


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


def find_taskbar() -> int:
    return user32.FindWindowW("Shell_TrayWnd", None)


def tray_notify_left(tray: int):
    tnw = user32.FindWindowExW(tray, None, "TrayNotifyWnd", None)
    if not tnw:
        return None
    rect = wintypes.RECT()
    user32.GetWindowRect(tnw, ctypes.byref(rect))
    return rect.left


def zorder_index(tray: int, target: int):
    """Position among tray children, front to back. 0 == topmost."""
    child = user32.GetWindow(tray, GW_CHILD)
    idx, total, found = 0, 0, -1
    while child:
        if child == target:
            found = idx
        idx += 1
        total += 1
        child = user32.GetWindow(child, GW_HWNDNEXT)
    return found, total


def screen_pixel(x: int, y: int):
    dc = user32.GetDC(None)
    try:
        value = gdi32.GetPixel(dc, x, y)
    finally:
        user32.ReleaseDC(None, dc)
    if value == 0xFFFFFFFF:
        return None
    return value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF


def make_wndproc():
    def wndproc(hwnd, msg, wparam, lparam):
        if msg == WM_PAINT:
            ps = PAINTSTRUCT()
            hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
            try:
                rect = wintypes.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rect))
                brush = gdi32.CreateSolidBrush(PROBE_BGR)
                user32.FillRect(hdc, ctypes.byref(rect), brush)
                gdi32.DeleteObject(brush)
            finally:
                user32.EndPaint(hwnd, ctypes.byref(ps))
            return 0
        if msg == WM_ERASEBKGND:
            return 1
        if msg == WM_NCHITTEST:
            return HTTRANSPARENT
        if msg == WM_DESTROY:
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    return WNDPROC(wndproc)


def pump(seconds: float) -> None:
    msg = wintypes.MSG()
    deadline = time.time() + seconds
    while time.time() < deadline:
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        time.sleep(0.02)


def probe(tray: int, tray_rect, x: int, y: int, hinst: int, proc, *, layered: bool):
    """Create the child, paint it, then read the screen back. Returns a report."""
    ex_style = WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | (WS_EX_LAYERED if layered else 0)
    hwnd = user32.CreateWindowExW(
        ex_style, "ClaudeUsageBarSpike", "spike", WS_CHILD | WS_VISIBLE,
        x, y, BAR_W, BAR_H, tray, None, hinst, None,
    )
    if not hwnd:
        return {"ok": False, "reason": f"CreateWindowExW: {ctypes.get_last_error()}"}
    if layered:
        user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)

    user32.SetWindowPos(hwnd, HWND_TOP, 0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
    pump(SETTLE_SECONDS)

    index, total = zorder_index(tray, hwnd)
    centre_x = tray_rect.left + x + BAR_W // 2
    centre_y = tray_rect.top + y + BAR_H // 2
    samples = [
        screen_pixel(centre_x, centre_y),
        screen_pixel(centre_x - 40, centre_y),
        screen_pixel(centre_x + 40, centre_y),
    ]
    hits = sum(1 for s in samples if s == PROBE_RGB)

    user32.DestroyWindow(hwnd)
    pump(0.3)
    return {
        "ok": hits == len(samples),
        "zorder": f"{index}/{total}",
        "samples": samples,
        "hits": f"{hits}/{len(samples)}",
    }


def main() -> int:
    tray = find_taskbar()
    if not tray:
        print("FAIL: Shell_TrayWnd not found")
        return 2

    tray_rect = wintypes.RECT()
    user32.GetWindowRect(tray, ctypes.byref(tray_rect))
    print(f"Shell_TrayWnd hwnd={tray} rect=({tray_rect.left},{tray_rect.top},"
          f"{tray_rect.right},{tray_rect.bottom})")

    anchor = tray_notify_left(tray) or (tray_rect.right - 200)
    x = (anchor - 12 - BAR_W) - tray_rect.left
    y = ((tray_rect.bottom - tray_rect.top) - BAR_H) // 2
    print(f"probe at parent-relative ({x},{y}) size {BAR_W}x{BAR_H}\n")

    hinst = kernel32.GetModuleHandleW(None)
    proc = make_wndproc()  # keep alive for the window lifetime
    wc = WNDCLASSEX()
    wc.cbSize = ctypes.sizeof(WNDCLASSEX)
    wc.style = 0
    wc.lpfnWndProc = proc
    wc.cbClsExtra = 0
    wc.cbWndExtra = 0
    wc.hInstance = hinst
    wc.hIcon = None
    wc.hCursor = None
    wc.hbrBackground = None
    wc.lpszMenuName = None
    wc.lpszClassName = "ClaudeUsageBarSpike"
    wc.hIconSm = None
    if not user32.RegisterClassExW(ctypes.byref(wc)):
        print("FAIL: RegisterClassExW", ctypes.get_last_error())
        return 2

    plain = probe(tray, tray_rect, x, y, hinst, proc, layered=False)
    print(f"plain GDI child      z-order {plain.get('zorder')}  "
          f"pikseller {plain.get('hits')}  {plain.get('samples')}")

    layered = probe(tray, tray_rect, x, y, hinst, proc, layered=True)
    print(f"WS_EX_LAYERED child  z-order {layered.get('zorder')}  "
          f"pikseller {layered.get('hits')}  {layered.get('samples')}")

    user32.UnregisterClassW("ClaudeUsageBarSpike", hinst)
    print()

    if layered["ok"]:
        note = "" if plain["ok"] else " (plain child invisible - LAYERED is required)"
        print(f"VERDICT: EMBED OK{note}")
        return 0
    print("VERDICT: EMBED UNSTABLE - floating mode should be the primary path")
    return 1


if __name__ == "__main__":
    sys.exit(main())
