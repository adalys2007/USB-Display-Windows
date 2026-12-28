"""Touch ABI, gestures, bounds, watchdog and authenticated WS integration."""
import asyncio
import ctypes
import threading
import time
import unittest
from unittest.mock import Mock
import aiohttp

from main import arguments
from streaming_server import StreamServer
from tui import DisplayState
from windows_display import Monitor
from windows_input import (Contact, NativeContact, TouchController, TouchSession, WinTouch, RECT,
    POINTER_INFO, POINTER_TOUCH_INFO, MONITORINFOEXW, desktop_point, parse_contacts,
    DOWN, UPDATE, UP, CANCELED, INRANGE, INCONTACT)

TARGET = Monitor(r"\\.\DISPLAY2", 2, (-1280, -100, 0, 620), False,
                 "Virtual Display Driver", r"ROOT\MTTVDD")

class Recorder:
    def __init__(self):
        self.frames=[]
    def inject(self, contacts):
        self.frames.append(list(contacts))

class TouchTests(unittest.TestCase):
    def test_abi_and_opt_in(self):
        self.assertEqual(tuple(map(ctypes.sizeof,(POINTER_INFO,POINTER_TOUCH_INFO,MONITORINFOEXW))),
                         (96,144,104))
        self.assertFalse(arguments([]).touch)
        self.assertTrue(arguments(["--touch"]).touch)

    def test_parse_untrusted(self):
        self.assertEqual(parse_contacts("touch:[[7,0.25,1],[9,1,0]]"),
                         (Contact(7,.25,1.),Contact(9,1.,0.)))
        self.assertEqual(parse_contacts("touch:[]"),())
        for bad in ("touch:{}", "touch:[[1,-1,0]]", "touch:[[1,0,1.1]]",
                    "touch:[[1,NaN,0]]", "touch:[[true,0,0]]",
                    "touch:[[1,0,0],[1,1,1]]", "touch:[[1,0]]",
                    "touch:[[2147483648,0,0]]", "touch:"+str([[i,0,0] for i in range(11)])):
            self.assertIsNone(parse_contacts(bad),bad)

    def test_negative_desktop_and_right_bottom_edges(self):
        self.assertEqual(desktop_point(TARGET.rect,0,0),(-1280,-100))
        self.assertEqual(desktop_point(TARGET.rect,1,1),(-1,619))
        self.assertEqual(desktop_point((1920,0,3200,720),1,0),(3199,0))

    def test_native_coordinate_guard(self):
        # Simulate GetMonitorInfoW and inspect the exact Win32 frame.
        native=object.__new__(WinTouch)
        native.target=TARGET
        native.u=Mock()
        native.u.MonitorFromPoint.return_value=123
        native.u.InjectTouchInput.return_value=1
        def monitor_info(handle, ptr):
            info=ctypes.cast(ptr,ctypes.POINTER(MONITORINFOEXW)).contents
            info.rcMonitor=RECT(*TARGET.rect)
            unit=TARGET.name.encode("utf-16-le")
            ctypes.memmove(info.szDevice,unit,len(unit))
            return 1
        native.u.GetMonitorInfoW.side_effect=monitor_info
        native.inject([NativeContact(1,-1000,0,INRANGE|INCONTACT|DOWN)])
        self.assertEqual(native.u.InjectTouchInput.call_count,1)
        count, frame=native.u.InjectTouchInput.call_args.args
        self.assertEqual(count,1)
        self.assertEqual(frame[0].pointerInfo.pointerId,1)
        self.assertEqual(frame[0].pointerInfo.ptPixelLocation.x,-1000)
        def wrong_monitor(handle,ptr):
            monitor_info(handle,ptr)
            ctypes.cast(ptr,ctypes.POINTER(MONITORINFOEXW)).contents.dwFlags=1
            return 1
        native.u.GetMonitorInfoW.side_effect=wrong_monitor
        with self.assertRaisesRegex(RuntimeError,"topology changed"):
            native.inject([NativeContact(1,-1000,0,UPDATE)])
        self.assertEqual(native.u.InjectTouchInput.call_count,1)
        with self.assertRaises(ValueError):
            desktop_point(TARGET.rect,1.1,0)

    def test_tap_drag_two_fingers_and_release(self):
        recording=Recorder()
        session=TouchSession(TARGET,recording)
        session.apply((Contact(8,0,0),))
        first=recording.frames[-1]
        self.assertEqual(first,[NativeContact(1,-1280,-100,INRANGE|INCONTACT|DOWN)])
        session.apply((Contact(8,.5,.5),Contact(9,1,1)))
        second=recording.frames[-1]
        self.assertEqual(second[0].flags,INRANGE|INCONTACT|UPDATE)
        self.assertEqual(second[1],NativeContact(2,-1,619,INRANGE|INCONTACT|DOWN))
        session.hold()
        self.assertTrue(all(c.flags==INRANGE|INCONTACT|UPDATE for c in recording.frames[-1]))
        session.apply((Contact(9,.9,.9),))
        self.assertEqual(recording.frames[-1][0],NativeContact(1,second[0].x,second[0].y,UP))
        self.assertEqual(recording.frames[-1][1].flags,INRANGE|INCONTACT|UPDATE)
        session.apply(())
        self.assertEqual(recording.frames[-1][0].flags,UP)
        self.assertFalse(session.active)

    def test_all_ten_contacts_replaced_and_canceled(self):
        recording=Recorder(); session=TouchSession(TARGET,recording)
        session.apply(tuple(Contact(i,0,0) for i in range(10)))
        session.apply(tuple(Contact(i,1,1) for i in range(10,20)))
        self.assertEqual([len(f) for f in recording.frames],[10,10,10])
        self.assertTrue(all(c.flags==UP for c in recording.frames[1]))
        self.assertTrue(all(c.flags==INRANGE|INCONTACT|DOWN for c in recording.frames[2]))
        session.cancel()
        self.assertTrue(all(c.flags==UP|CANCELED for c in recording.frames[-1]))
        self.assertFalse(session.active)

    def test_worker_disconnect_watchdog_and_close(self):
        recording=Recorder()
        controller=TouchController(TARGET,lambda _:None,lambda _:recording).start()
        try:
            controller.submit((Contact(1,.5,.5),))
            deadline=time.monotonic()+1
            while not recording.frames and time.monotonic()<deadline: time.sleep(.01)
            self.assertTrue(recording.frames)
            # No contact snapshots: release even if WebSocket is not closed.
            deadline=time.monotonic()+2
            while not any(c.flags==UP|CANCELED for f in recording.frames for c in f) and time.monotonic()<deadline:
                time.sleep(.02)
            self.assertTrue(any(c.flags==UP|CANCELED for f in recording.frames for c in f))
            self.assertFalse(controller.submit((Contact(1,.5,.5),)))
            controller.submit(())
            controller.submit((Contact(2,.2,.2),))
            deadline=time.monotonic()+1
            while recording.frames[-1][0].flags != INRANGE|INCONTACT|DOWN and time.monotonic()<deadline:
                time.sleep(.01)
            controller.cancel()
        finally:
            self.assertTrue(controller.close())
        self.assertEqual(recording.frames[-1][0].flags,UP|CANCELED)

    def test_worker_error_disables_future_input(self):
        injector=Mock()
        injector.inject.side_effect=RuntimeError("Virtual monitor changed")
        controller=TouchController(TARGET,lambda _:None,lambda _:injector).start()
        try:
            controller.submit((Contact(1,.5,.5),))
            deadline=time.monotonic()+1
            while not controller.error and time.monotonic()<deadline: time.sleep(.01)
            self.assertIsNotNone(controller.error)
            self.assertFalse(controller.submit((Contact(2,0,0),)))
        finally:
            self.assertTrue(controller.close())


class SocketTouchTests(unittest.IsolatedAsyncioTestCase):
    async def test_input_opt_in_and_disconnect(self):
        state=DisplayState()
        fullscreen=Mock()
        server=StreamServer(0,threading.Event(),fullscreen,state,lambda _:None)
        await server.start()
        controller=Mock()
        try:
            url=f"http://127.0.0.1:{server.port}"
            async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as http:
                async with http.get(url+f"/pair/{server.token}/auto-hw") as response:
                    await response.read()
                ws=await http.ws_connect(url+"/ws",origin=url)
                self.assertEqual(await ws.receive_str(),"audio:off")
                await ws.send_str("touch:[[1,0.5,0.5]]")
                await asyncio.sleep(.02)
                controller.submit.assert_not_called()
                server.set_touch(controller)
                self.assertEqual(await ws.receive_str(),"input:touch")
                self.assertTrue(state.touch_enabled)
                await ws.send_str("touch:[[4,0.25,0.5]]")
                await ws.send_str("touch:[[4,1.1,0.5]]")
                await ws.send_str("need_fullscreen")
                await asyncio.sleep(.03)
                controller.submit.assert_called_once_with((Contact(4,.25,.5),))
                fullscreen.assert_not_called()
                await ws.close()
                for _ in range(20):
                    if not state.client_connected: break
                    await asyncio.sleep(.01)
                controller.cancel.assert_called()
                server.set_touch(None)
                self.assertFalse(state.touch_enabled)
        finally:
            await server.stop()
