"""Scoped power requests for critical jobs; never change Windows Update policy.

Power requests can defer automatic update restarts, but do not override forced
restarts or administrator deadlines. Closing the handle also releases requests
if the process dies. No display or away-mode request is made.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes


class _ReasonContext(ctypes.Structure):
    # POWER_REQUEST_CONTEXT_SIMPLE_STRING selects the pointer member of the
    # native union. Its size/alignment matches the detailed-reason member too
    # only when the complete union is declared (important on 64-bit Windows).
    class _Detailed(ctypes.Structure):
        _fields_ = [("module", wintypes.HMODULE), ("id", wintypes.ULONG),
                    ("count", wintypes.ULONG), ("strings", ctypes.POINTER(wintypes.LPWSTR))]

    class _Reason(ctypes.Union):
        pass

    _Reason._fields_ = (("simple", wintypes.LPWSTR), ("detailed", _Detailed))
    _fields_ = [("version", wintypes.ULONG), ("flags", wintypes.DWORD), ("reason", _Reason)]


class WindowsPowerRequest:
    def __init__(self, *, kernel32=None):
        self._kernel32 = kernel32
        self._handle = None
        self._types = []

    @property
    def active(self):
        return self._handle is not None and self._types == [1, 3]

    def _api(self):
        if self._kernel32 is None:
            self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        api = self._kernel32
        api.PowerCreateRequest.argtypes = [ctypes.POINTER(_ReasonContext)]
        api.PowerCreateRequest.restype = wintypes.HANDLE
        for name in ("PowerSetRequest", "PowerClearRequest"):
            function = getattr(api, name)
            function.argtypes = [wintypes.HANDLE, ctypes.c_int]
            function.restype = wintypes.BOOL
        api.CloseHandle.argtypes = [wintypes.HANDLE]
        api.CloseHandle.restype = wintypes.BOOL
        return api

    @staticmethod
    def _error(operation):
        return ctypes.WinError(ctypes.get_last_error(), operation)

    def acquire(self):
        if self.active:
            return
        if self._handle is not None:
            self.release()
        api = self._api()
        context = _ReasonContext()
        context.flags = 1  # POWER_REQUEST_CONTEXT_SIMPLE_STRING, version 0
        context.reason.simple = "DragonTools verarbeitet Dateien. Bitte Auftragsende abwarten."
        handle = api.PowerCreateRequest(ctypes.byref(context))
        if not handle or handle == ctypes.c_void_p(-1).value:
            raise self._error("Windows-Energieanforderung erstellen")
        self._handle = handle
        try:
            for request_type in (1, 3):  # SystemRequired, ExecutionRequired
                if not api.PowerSetRequest(handle, request_type):
                    raise self._error("Windows-Energieanforderung aktivieren")
                self._types.append(request_type)
        except OSError:
            self.release()
            raise

    def release(self):
        if self._handle is None:
            return
        api = self._api()
        # Closing the handle releases every remaining request, even if an
        # individual ClearRequest fails. Retain ownership if CloseHandle fails.
        for request_type in self._types[:]:
            if api.PowerClearRequest(self._handle, request_type):
                self._types.remove(request_type)
        if not api.CloseHandle(self._handle):
            raise self._error("Windows-Energieanforderung freigeben")
        self._handle = None
        self._types.clear()
