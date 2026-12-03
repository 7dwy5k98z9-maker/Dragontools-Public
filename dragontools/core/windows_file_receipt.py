"""Open a local NTFS file for an in-process content receipt check."""
from __future__ import annotations

import ctypes
import msvcrt
import os
from ctypes import wintypes

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_create_file = _kernel32.CreateFileW
_create_file.argtypes = (
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
)
_create_file.restype = wintypes.HANDLE
_close_handle = _kernel32.CloseHandle
_close_handle.argtypes = (wintypes.HANDLE,)
_close_handle.restype = wintypes.BOOL
_volume_info = _kernel32.GetVolumeInformationByHandleW
_volume_info.argtypes = (
    wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.LPDWORD,
    wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPWSTR, wintypes.DWORD,
)
_volume_info.restype = wintypes.BOOL
_file_info = _kernel32.GetFileInformationByHandleEx
_file_info.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
_file_info.restype = wintypes.BOOL

_GENERIC_READ = 0x80000000
_FILE_SHARE_READ = 1
_FILE_SHARE_DELETE = 4
_OPEN_EXISTING = 3
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_FILE_BASIC_INFO = 0


class _FileBasicInfo(ctypes.Structure):
    _fields_ = [
        ("creation_time", ctypes.c_longlong),
        ("access_time", ctypes.c_longlong),
        ("write_time", ctypes.c_longlong),
        ("change_time", ctypes.c_longlong),
        ("attributes", wintypes.DWORD),
    ]


def open_ntfs_receipt_reader(path):
    """Return a reader that excludes data writers, or None for a full-check fallback."""
    handle = _create_file(
        str(path), _GENERIC_READ, _FILE_SHARE_READ | _FILE_SHARE_DELETE, None, _OPEN_EXISTING,
        _FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if handle in (None, _INVALID_HANDLE):
        return None
    try:
        filesystem = ctypes.create_unicode_buffer(32)
        if not _volume_info(handle, None, 0, None, None, None, filesystem, len(filesystem)):
            return None
        if filesystem.value != "NTFS":
            return None
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        handle = None  # Ownership was transferred to the file descriptor.
        try:
            return os.fdopen(fd, "rb")
        except Exception:
            os.close(fd)
            raise
    finally:
        if handle is not None:
            _close_handle(handle)


def ntfs_change_time(reader):
    info = _FileBasicInfo()
    handle = msvcrt.get_osfhandle(reader.fileno())
    if _file_info(handle, _FILE_BASIC_INFO, ctypes.byref(info), ctypes.sizeof(info)):
        return info.change_time or None
    return None
