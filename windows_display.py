"""Win32 display enumeration and topology. No primary/mirroring fallback."""
from dataclasses import dataclass
import ctypes
import sys
import time


@dataclass(frozen=True)
class Monitor:
    name: str
    index: int
    rect: tuple
    primary: bool
    adapter: str
    hardware: str

    @property
    def size(self):
        l,t,r,b = self.rect
        return r-l,b-t

    @property
    def is_vdd(self):
        return "mttvdd" in self.hardware.lower() or self.adapter.casefold() == "virtual display driver"


def dpi_awareness():
    if sys.platform == "win32":
        # Per-monitor V2; physical pixels rather than DPI-virtualized coordinates.
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))


def monitors():
    import win32api
    adapters = {}
    i = 0
    while True:
        try:
            d = win32api.EnumDisplayDevices(None, i)
        except Exception:
            break
        adapters[d.DeviceName] = (d.DeviceString, d.DeviceID)
        i += 1
    result = []
    for index, (handle, _, rect) in enumerate(win32api.EnumDisplayMonitors(), 1):
        info = win32api.GetMonitorInfo(handle)
        name = info["Device"]
        desc, hardware = adapters.get(name, ("",""))
        result.append(Monitor(name, index, tuple(rect), bool(info["Flags"] & 1), desc, hardware))
    return result


def select_virtual(before, current):
    old = {m.name for m in before}
    candidates = [m for m in current if m.is_vdd and not m.primary and m.name not in old]
    if len(candidates) != 1:
        raise RuntimeError("Expected exactly one new, non-primary MttVDD display; found " + str(candidates))
    m = candidates[0]
    for other in current:
        if other == m:
            continue
        a,b,c,d = m.rect
        e,f,g,h = other.rect
        if max(a,e) < min(c,g) and max(b,f) < min(d,h):
            raise RuntimeError("Virtual display overlaps another monitor (clone/mirror), refusing capture.")
    return m


def extend():
    # SDC_TOPOLOGY_EXTEND | SDC_APPLY. Only used if normal arrival fails.
    result = ctypes.windll.user32.SetDisplayConfig(0, None, 0, None, 0x4 | 0x80)
    if result:
        raise RuntimeError(f"SetDisplayConfig(EXTEND) failed: Win32 {result}")


def set_mode(name, width, height, fps):
    import win32api, win32con
    mode = win32api.EnumDisplaySettings(name, win32con.ENUM_CURRENT_SETTINGS)
    mode.PelsWidth, mode.PelsHeight = width, height
    mode.DisplayFrequency = fps
    mode.Fields = win32con.DM_PELSWIDTH | win32con.DM_PELSHEIGHT | win32con.DM_DISPLAYFREQUENCY
    result = win32api.ChangeDisplaySettingsEx(name, mode, 0)
    if result != 0:
        raise RuntimeError(f"Windows refused {width}x{height}@{fps} Hz for {name}: DISP_CHANGE {result}")


def refresh_rate(name):
    import win32api, win32con
    return win32api.EnumDisplaySettings(name, win32con.ENUM_CURRENT_SETTINGS).DisplayFrequency


def wait_virtual(before, timeout=12):
    deadline = time.monotonic() + timeout
    error = None
    while time.monotonic() < deadline:
        try:
            return select_virtual(before, monitors())
        except RuntimeError as exc:
            error = exc
        time.sleep(.25)
    raise RuntimeError(f"Virtual display not independently attached: {error}")


# QueryDisplayConfig snapshots are opaque arrays of documented ABI structs.
# DISPLAYCONFIG_PATH_INFO: 72 bytes; DISPLAYCONFIG_MODE_INFO: 64 bytes on x64.
class PathInfo(ctypes.Structure):
    _fields_ = [("data", ctypes.c_uint32 * 18)]


class ModeInfo(ctypes.Structure):
    _fields_ = [("data", ctypes.c_uint64 * 8)]


def snapshot_topology():
    u = ctypes.windll.user32
    for _ in range(4):
        np, nm = ctypes.c_uint32(), ctypes.c_uint32()
        code = u.GetDisplayConfigBufferSizes(2, ctypes.byref(np), ctypes.byref(nm))
        if code:
            raise RuntimeError(f"GetDisplayConfigBufferSizes: {code}")
        paths, modes = (PathInfo*np.value)(), (ModeInfo*nm.value)()
        code = u.QueryDisplayConfig(2, ctypes.byref(np), paths, ctypes.byref(nm), modes, None)
        if code == 122:
            continue
        if code:
            raise RuntimeError(f"QueryDisplayConfig: {code}")
        return np.value, paths, nm.value, modes
    raise RuntimeError("Display topology kept changing")


def restore_topology(snapshot):
    np, paths, nm, modes = snapshot
    # SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_APPLY
    code = ctypes.windll.user32.SetDisplayConfig(np, paths, nm, modes, 0x20 | 0x80)
    if code:
        raise RuntimeError(f"Could not restore prior display topology: Win32 {code}")
