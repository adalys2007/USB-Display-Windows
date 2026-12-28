"""Opt-in Windows multi-touch injection, scoped to the verified virtual monitor.

The browser sends complete, normalized contact snapshots over authenticated
WebSocket text messages. One dedicated worker owns the native injection context.
"""
from collections import deque
import ctypes as C
from dataclasses import dataclass
import json
import math
import threading
import time

MAX_CONTACTS = 10
HOLD_INTERVAL = .05
CONTACT_TIMEOUT = .8
QUEUE_LIMIT = 64
MAX_EVENT_AGE = .35
PT_TOUCH = 2
INRANGE, INCONTACT = 0x2, 0x4
DOWN, UPDATE, UP, CANCELED = 0x10000, 0x20000, 0x40000, 0x8000
ERROR_NOT_READY = 21
U32, I32, U64 = C.c_uint32, C.c_int32, C.c_uint64


class POINT(C.Structure):
    _fields_ = [("x", I32), ("y", I32)]


class RECT(C.Structure):
    _fields_ = [(name, I32) for name in ("left", "top", "right", "bottom")]


class POINTER_INFO(C.Structure):
    _fields_ = [
        ("pointerType", U32), ("pointerId", U32), ("frameId", U32), ("pointerFlags", U32),
        ("sourceDevice", C.c_void_p), ("hwndTarget", C.c_void_p),
        ("ptPixelLocation", POINT), ("ptHimetricLocation", POINT),
        ("ptPixelLocationRaw", POINT), ("ptHimetricLocationRaw", POINT),
        ("dwTime", U32), ("historyCount", U32), ("InputData", I32), ("dwKeyStates", U32),
        ("PerformanceCount", U64), ("ButtonChangeType", I32),
    ]


class POINTER_TOUCH_INFO(C.Structure):
    _fields_ = [("pointerInfo", POINTER_INFO), ("touchFlags", U32), ("touchMask", U32),
                ("rcContact", RECT), ("rcContactRaw", RECT), ("orientation", U32), ("pressure", U32)]


class MONITORINFOEXW(C.Structure):
    # WCHAR is 16 bits on Windows, even when testing this ABI on Linux.
    _fields_ = [("cbSize", U32), ("rcMonitor", RECT), ("rcWork", RECT),
                ("dwFlags", U32), ("szDevice", C.c_uint16 * 32)]


@dataclass(frozen=True)
class Contact:
    id: int
    x: float
    y: float


def parse_contacts(message):
    """Return immutable contacts, or None for malformed/untrusted messages."""
    if not message.startswith("touch:") or len(message) > 2048:
        return None
    try:
        value = json.loads(message[6:])
        if not isinstance(value, list) or len(value) > MAX_CONTACTS:
            return None
        contacts, ids = [], set()
        for item in value:
            if not isinstance(item, list) or len(item) != 3:
                return None
            id_, x, y = item
            if type(id_) is not int or not 0 <= id_ <= 0x7fffffff or id_ in ids:
                return None
            if any(type(n) not in (int, float) or not math.isfinite(n) or not 0 <= n <= 1
                   for n in (x, y)):
                return None
            ids.add(id_)
            contacts.append(Contact(id_, float(x), float(y)))
        return tuple(contacts)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None


def desktop_point(rect, x, y):
    left, top, right, bottom = rect
    if right <= left or bottom <= top:
        raise ValueError("Invalid monitor rectangle")
    if not (math.isfinite(x) and math.isfinite(y) and 0 <= x <= 1 and 0 <= y <= 1):
        raise ValueError("Invalid normalized touch coordinate")
    return left + round(x * (right-left-1)), top + round(y * (bottom-top-1))


@dataclass(frozen=True)
class NativeContact:
    slot: int
    x: int
    y: int
    flags: int


class WinTouch:
    """Native user32 calls; initialized and used on the same worker thread."""
    def __init__(self, target):
        if target.primary or not target.is_vdd:
            raise RuntimeError("Touch requires a non-primary MttVDD monitor")
        if (C.sizeof(POINTER_INFO), C.sizeof(POINTER_TOUCH_INFO), C.sizeof(MONITORINFOEXW)) != (96,144,104):
            raise RuntimeError("Unexpected Windows x64 touch ABI")
        self.target = target
        self.u = C.WinDLL("user32", use_last_error=True)
        self.u.InitializeTouchInjection.argtypes = [U32,U32]
        self.u.InitializeTouchInjection.restype = I32
        self.u.InjectTouchInput.argtypes = [U32,C.POINTER(POINTER_TOUCH_INFO)]
        self.u.InjectTouchInput.restype = I32
        self.u.MonitorFromPoint.argtypes = [POINT,U32]
        self.u.MonitorFromPoint.restype = C.c_void_p
        self.u.GetMonitorInfoW.argtypes = [C.c_void_p,C.POINTER(MONITORINFOEXW)]
        self.u.GetMonitorInfoW.restype = I32
        # Ensure physical pixel coordinates on a per-monitor-DPI-aware thread.
        self.u.SetThreadDpiAwarenessContext.argtypes = [C.c_void_p]
        self.u.SetThreadDpiAwarenessContext.restype = C.c_void_p
        self.u.SetThreadDpiAwarenessContext(C.c_void_p(-4))
        if not self.u.InitializeTouchInjection(MAX_CONTACTS, 3):
            raise C.WinError(C.get_last_error())

    def verify_point(self, x, y):
        """Reject stale topology or primary/other-monitor coordinates."""
        handle = self.u.MonitorFromPoint(POINT(x,y),0)
        info = MONITORINFOEXW()
        info.cbSize = C.sizeof(info)
        if not handle or not self.u.GetMonitorInfoW(handle,C.byref(info)):
            raise RuntimeError("Touch point no longer belongs to a monitor")
        device = bytes(info.szDevice).decode("utf-16-le").split("\0",1)[0]
        r = info.rcMonitor
        rect = (r.left,r.top,r.right,r.bottom)
        if device.casefold() != self.target.name.casefold() or info.dwFlags & 1 or rect != self.target.rect:
            raise RuntimeError("Virtual monitor topology changed; touch stopped")

    def inject(self, contacts):
        if not contacts:
            return
        frame = (POINTER_TOUCH_INFO * len(contacts))()
        for i, contact in enumerate(contacts):
            self.verify_point(contact.x,contact.y)
            info = frame[i]
            p = info.pointerInfo
            p.pointerType, p.pointerId, p.pointerFlags = PT_TOUCH, contact.slot, contact.flags
            p.ptPixelLocation = POINT(contact.x,contact.y)
            # Leave optional contact area, pressure and timestamps unset.
            # Windows supplies the default contact geometry and current timestamp.
        for _ in range(5):
            if self.u.InjectTouchInput(len(frame),frame):
                return
            error = C.get_last_error()
            if error != ERROR_NOT_READY:
                raise C.WinError(error)
            # Closely spaced down/up frames can hit the native timestamp limit.
            time.sleep(.001)
        raise C.WinError(ERROR_NOT_READY)


class TouchSession:
    """Converts full-contact snapshots to valid Win32 multi-contact frames."""
    def __init__(self, target, injector):
        self.target, self.injector = target, injector
        self.active = {}  # browser id -> (Windows pointer id, last desktop x,y)

    def apply(self, contacts):
        incoming = {c.id:c for c in contacts}
        # Emit UP at exactly the last injected location. Keep every retained
        # contact in the same frame, even if that finger did not move.
        frame, next_active = [], {}
        used = {slot for slot,_,_ in self.active.values()}
        released = set(self.active) - set(incoming)
        for id_, (slot,x,y) in self.active.items():
            if id_ in released:
                frame.append(NativeContact(slot,x,y,UP))
            else:
                c = incoming[id_]
                x,y = desktop_point(self.target.rect,c.x,c.y)
                frame.append(NativeContact(slot,x,y,INRANGE|INCONTACT|UPDATE))
                next_active[id_] = (slot,x,y)
        new_contacts = [c for c in contacts if c.id not in self.active]
        # If a simultaneous replacement would exceed the native frame capacity,
        # finish the releases first; then send the new DOWNs in a second frame.
        if len(frame)+len(new_contacts)>MAX_CONTACTS:
            self.injector.inject(frame)
            self.active = dict(next_active)
            used = {slot for slot,_,_ in next_active.values()}
            frame = [NativeContact(slot,x,y,INRANGE|INCONTACT|UPDATE)
                     for slot,x,y in next_active.values()]
        for c in new_contacts:
            slot = next(s for s in range(1,MAX_CONTACTS+1) if s not in used)
            used.add(slot)
            x,y = desktop_point(self.target.rect,c.x,c.y)
            frame.append(NativeContact(slot,x,y,INRANGE|INCONTACT|DOWN))
            next_active[c.id] = (slot,x,y)
        if frame:
            self.injector.inject(frame)
        self.active = next_active

    def hold(self):
        if self.active:
            self.injector.inject([NativeContact(slot,x,y,INRANGE|INCONTACT|UPDATE)
                                  for slot,x,y in self.active.values()])

    def cancel(self):
        if self.active:
            try:
                self.injector.inject([NativeContact(slot,x,y,CANCELED|UP)
                                      for slot,x,y in self.active.values()])
            finally:
                self.active.clear()


class TouchController:
    """Nonblocking bounded handoff to a worker; cancel on stale/disconnected input."""
    def __init__(self,target,log=print,injector_factory=WinTouch):
        self.target,self.log,self.injector_factory = target,log,injector_factory
        self.cv = threading.Condition()
        self.events = deque()
        self.ready = threading.Event()
        self.closed = False
        self.wait_empty = False
        self.error = None
        self.release_error = None
        self.worker = None

    def start(self):
        self.worker = threading.Thread(target=self._run,name="touch-injection",daemon=True)
        self.worker.start()
        if not self.ready.wait(5):
            self.close()
            raise RuntimeError("Touch initialization timed out")
        if self.error:
            self.close()
            raise RuntimeError(f"Touch initialization: {self.error}")
        return self

    def submit(self, contacts):
        with self.cv:
            if self.closed or self.error:
                return False
            if self.wait_empty:
                if not contacts:
                    self.wait_empty = False
                return False
            if len(self.events) >= QUEUE_LIMIT:
                self.events.clear()
                self.events.append((time.monotonic(),None))
                self.wait_empty = bool(contacts)
            else:
                self.events.append((time.monotonic(),contacts))
            self.cv.notify()
            return True

    def cancel(self):
        with self.cv:
            if self.closed:
                return
            self.events.clear()
            self.events.append((time.monotonic(),None))
            self.wait_empty = False
            self.cv.notify()

    def _run(self):
        session = None
        last_received = 0.
        try:
            session = TouchSession(self.target,self.injector_factory(self.target))
            self.ready.set()
            while True:
                with self.cv:
                    if not self.events and not self.closed:
                        self.cv.wait(HOLD_INTERVAL)
                    if self.closed:
                        break
                    event = self.events.popleft() if self.events else None
                now = time.monotonic()
                if event is not None:
                    received, contacts = event
                    if contacts is None:
                        session.cancel()
                    elif now-received > MAX_EVENT_AGE:
                        session.cancel()
                        with self.cv:
                            self.events.clear()
                            self.wait_empty = bool(contacts)
                    else:
                        session.apply(contacts)
                        last_received = received
                elif session.active:
                    if now-last_received > CONTACT_TIMEOUT:
                        session.cancel()
                        with self.cv:
                            self.wait_empty = True
                    else:
                        session.hold()
        except Exception as exc:
            self.error = exc
            self.log(f"Touch disabled: {exc}")
        finally:
            if session:
                try:
                    session.cancel()
                except Exception as exc:
                    self.release_error = exc
                    self.log(f"Touch release: {exc}")
            self.ready.set()

    def close(self):
        with self.cv:
            self.closed = True
            self.events.clear()
            self.cv.notify_all()
        if self.worker:
            self.worker.join(3)
            return not self.worker.is_alive() and self.release_error is None
        return True
