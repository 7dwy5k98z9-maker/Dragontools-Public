import ctypes
import os
from ctypes import wintypes
from unittest.mock import Mock

import pytest

from dragontools.core.windows_power_request import WindowsPowerRequest, _ReasonContext


def fake_api():
    api = Mock()
    api.PowerCreateRequest.return_value = (1 << 40) + 123
    api.PowerSetRequest.return_value = 1
    api.PowerClearRequest.return_value = 1
    api.CloseHandle.return_value = 1
    return api


def test_requests_are_balanced_and_repeated_acquire_does_not_increment():
    api = fake_api()
    request = WindowsPowerRequest(kernel32=api)
    request.acquire()
    request.acquire()
    assert request.active
    assert [c.args[1] for c in api.PowerSetRequest.call_args_list] == [1, 3]
    api.PowerCreateRequest.assert_called_once()
    assert api.PowerCreateRequest.restype is wintypes.HANDLE
    request.release()
    request.release()
    assert not request.active
    assert [c.args[1] for c in api.PowerClearRequest.call_args_list] == [1, 3]
    api.CloseHandle.assert_called_once_with((1 << 40) + 123)


@pytest.mark.parametrize("handle", [None, ctypes.c_void_p(-1).value])
def test_create_failure_never_claims_protection(handle, monkeypatch):
    api = fake_api()
    api.PowerCreateRequest.return_value = handle
    request = WindowsPowerRequest(kernel32=api)
    monkeypatch.setattr(request, "_error", lambda text: OSError(text))
    with pytest.raises(OSError):
        request.acquire()
    assert not request.active
    api.PowerSetRequest.assert_not_called()


def test_partial_failure_releases_first_request_and_allows_retry(monkeypatch):
    api = fake_api()
    api.PowerSetRequest.side_effect = [1, 0]
    request = WindowsPowerRequest(kernel32=api)
    monkeypatch.setattr(request, "_error", lambda text: OSError(text))
    with pytest.raises(OSError):
        request.acquire()
    assert not request.active
    api.PowerClearRequest.assert_called_once_with((1 << 40) + 123, 1)
    api.CloseHandle.assert_called_once()
    api.PowerSetRequest.side_effect = None
    request.acquire()
    assert request.active
    request.release()


def test_close_failure_retains_handle_for_cleanup_retry(monkeypatch):
    api = fake_api()
    request = WindowsPowerRequest(kernel32=api)
    monkeypatch.setattr(request, "_error", lambda text: OSError(text))
    request.acquire()
    api.CloseHandle.return_value = 0
    with pytest.raises(OSError):
        request.release()
    api.CloseHandle.return_value = 1
    request.release()
    assert not request.active
    assert api.CloseHandle.call_count == 2


def test_close_still_runs_when_clear_fails():
    api = fake_api()
    request = WindowsPowerRequest(kernel32=api)
    request.acquire()
    api.PowerClearRequest.return_value = 0
    request.release()
    api.CloseHandle.assert_called_once()
    assert not request.active


@pytest.mark.skipif(os.name != "nt", reason="Windows native power API")
def test_native_request_can_be_acquired_and_released():
    # No shutdown/restart, policy edits or persistent settings changes.
    assert ctypes.sizeof(_ReasonContext) == (32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24)
    request = WindowsPowerRequest()
    try:
        request.acquire()
        assert request.active
    finally:
        request.release()
    assert not request.active
