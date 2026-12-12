"""The worker opts out of Windows power throttling (app/worker.py full_speed)."""
import ctypes
import sys

import pytest

from app.config import get_settings
from app.worker import full_speed


def _throttling_state() -> tuple[int, int]:
    """(ControlMask, StateMask) of this process's execution-speed throttling."""
    from ctypes import wintypes

    class State(ctypes.Structure):
        _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

    k32 = ctypes.WinDLL("kernel32")
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.GetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    s = State(1, 0, 0)
    assert k32.GetProcessInformation(k32.GetCurrentProcess(), 4, ctypes.byref(s), ctypes.sizeof(s))
    return s.ControlMask, s.StateMask


@pytest.mark.skipif(sys.platform != "win32", reason="Windows power throttling only")
def test_full_speed_opts_this_process_out_of_throttling():
    assert full_speed() is True
    control, state = _throttling_state()
    assert control & 0x1 and not state & 0x1, "execution speed: controlled by us, not throttled"


def test_full_speed_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(get_settings(), "worker_full_speed", False)
    assert full_speed() is False
