"""Windows shell integration: AppUserModelID and taskbar-button progress."""
from __future__ import annotations

import ctypes
import logging
import uuid
from ctypes import POINTER, WINFUNCTYPE, byref, c_int, c_ulonglong, c_void_p, wintypes

log = logging.getLogger(__name__)


def set_app_id(app_id: str) -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
    except Exception:
        log.debug("SetCurrentProcessExplicitAppUserModelID failed", exc_info=True)


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        u = uuid.UUID(s)
        g = cls(u.time_low, u.time_mid, u.time_hi_version)
        g.Data4[:] = list(u.bytes[8:])
        return g


class TaskbarProgress:
    """Minimal ITaskbarList3 wrapper (progress bar on the taskbar button)."""
    NOPROGRESS, INDETERMINATE, NORMAL, ERROR, PAUSED = 0, 1, 2, 4, 8
    _CLSID = "56FDF344-FD6D-11d0-958A-006097C9A090"
    _IID = "EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF"

    def __init__(self, hwnd: int):
        self.hwnd = hwnd
        self.ptr = c_void_p()
        self._state = None
        try:
            ole32 = ctypes.windll.ole32
            ole32.CoInitialize(None)
            hr = ole32.CoCreateInstance(byref(_GUID.from_str(self._CLSID)), None, 1,
                                        byref(_GUID.from_str(self._IID)), byref(self.ptr))
            if hr != 0 or not self.ptr:
                self.ptr = None
                return
            self._fn(3, )()  # HrInit
        except Exception:
            log.debug("ITaskbarList3 unavailable", exc_info=True)
            self.ptr = None

    def _fn(self, index: int, *argtypes):
        vtbl = ctypes.cast(self.ptr, POINTER(POINTER(c_void_p))).contents
        proto = WINFUNCTYPE(ctypes.HRESULT, c_void_p, *argtypes)
        f = proto(vtbl[index])
        return lambda *a: f(self.ptr, *a)

    def set(self, state: int, value: float | None = None) -> None:
        if not self.ptr:
            return
        try:
            if state != self._state:
                self._fn(10, wintypes.HWND, c_int)(self.hwnd, state)       # SetProgressState
                self._state = state
            if value is not None and state in (self.NORMAL, self.ERROR, self.PAUSED):
                self._fn(9, wintypes.HWND, c_ulonglong, c_ulonglong)(self.hwnd, int(value * 10), 1000)
        except Exception:
            log.debug("taskbar progress call failed", exc_info=True)
