"""A system-wide keyboard shortcut.

`RegisterHotKey` with no window posts WM_HOTKEY to the registering thread's
message queue. Qt's Windows event loop hands every message it takes from that
queue to the native event filters first, so a filter on the GUI thread sees it.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, Signal

from ._win import user32

log = logging.getLogger(__name__)

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_F8 = 0x77

user32.RegisterHotKey.restype = wintypes.BOOL
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]


class _Filter(QAbstractNativeEventFilter):
    def __init__(self, owner: GlobalHotkey) -> None:
        super().__init__()
        self._owner = owner

    def nativeEventFilter(self, event_type, message):  # Qt API name
        if event_type == b"windows_generic_MSG" or event_type == "windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == self._owner.hotkey_id:
                self._owner.pressed.emit()
                return True, 0
        return False, 0


class GlobalHotkey(QObject):
    pressed = Signal()

    def __init__(
        self,
        modifiers: int,
        key: int,
        *,
        hotkey_id: int = 0xC1A0,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.hotkey_id = hotkey_id
        self._filter = _Filter(self)
        app = QCoreApplication.instance()
        if app is not None:
            app.installNativeEventFilter(self._filter)
        self._modifiers = modifiers | MOD_NOREPEAT
        self._key = key
        self.registered = False
        self.try_register()

    def try_register(self) -> bool:
        """Another program may hold the shortcut for a while; call again later."""
        if not self.registered:
            self.registered = bool(
                user32.RegisterHotKey(None, self.hotkey_id, self._modifiers, self._key)
            )
            if not self.registered:
                log.warning("could not register the hotkey (error %d)", ctypes.get_last_error())
        return self.registered

    def unregister(self) -> None:
        if self.registered:
            user32.UnregisterHotKey(None, self.hotkey_id)
            self.registered = False
        app = QCoreApplication.instance()
        if app is not None:
            app.removeNativeEventFilter(self._filter)
