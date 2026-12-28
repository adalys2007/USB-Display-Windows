"""Desktop controller lifecycle and existing engine integration without hardware."""
import asyncio
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, AsyncMock, patch
from desktop_controller import DesktopOptions, DesktopSession, load_options, save_options
from tui import DisplayState
from windows_display import Monitor

def wait_for(predicate,timeout=3):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        if predicate():return True
        time.sleep(.01)
    return predicate()


class DesktopOptionsTests(unittest.TestCase):
    def test_options_validation_and_opt_in(self):
        opts=DesktopOptions(touch=True,audio=True,encoder="nvenc",serial="ABC",fps=90)
        args=opts.arguments()
        self.assertEqual(args.resolution,(1280,720))
        self.assertEqual((args.fps,args.bitrate,args.encoder,args.serial),(90,4500,"nvenc","ABC"))
        self.assertTrue(args.touch and args.audio and args.no_tui)
        with self.assertRaises(ValueError):DesktopOptions(resolution="bogus").arguments()
        with self.assertRaises(ValueError):DesktopOptions(fps=121).arguments()

    def test_settings_restart_does_not_reenable_touch(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"settings.json"
            save_options(DesktopOptions(touch=True,serial="abc",fps=60),path)
            options=load_options(path)
            self.assertEqual(options.fps,60)
            self.assertFalse(options.touch)
            self.assertEqual(options.serial,"")
            path.write_text('{"resolution":"bogus"}',encoding="utf-8")
            self.assertEqual(load_options(path),DesktopOptions())


class DesktopBridgeTests(unittest.TestCase):
    def test_thread_actions_and_graceful_stop(self):
        seen=[]
        async def engine(args,bridge):
            loop=asyncio.get_running_loop()
            stop=asyncio.Event()
            key=threading.Event()
            actions=asyncio.Queue()
            bridge.bind(loop,stop,lambda a:loop.call_soon_threadsafe(actions.put_nowait,a),key)
            state=DisplayState(device_name="Phone",monitor_active=True)
            bridge.publish(state,"running")
            bridge.log("Connected")
            while not stop.is_set():
                if key.is_set():seen.append("keyframe");key.clear()
                try:seen.append(await asyncio.wait_for(actions.get(),.02))
                except asyncio.TimeoutError:pass
            bridge.log("Cleaned up")
            return 0
        desktop=DesktopSession(DesktopOptions(),engine).start()
        try:
            self.assertTrue(wait_for(lambda:desktop.bridge.snapshot()[0]=="running"))
            self.assertTrue(desktop.bridge.action("audio"))
            self.assertTrue(desktop.bridge.action("keyframe"))
            self.assertTrue(wait_for(lambda:"audio" in seen and "keyframe" in seen))
            self.assertEqual(desktop.bridge.snapshot()[1].device_name,"Phone")
            desktop.stop()
        finally:
            desktop.stop();desktop.thread.join(3)
        self.assertFalse(desktop.running())
        self.assertEqual(desktop.bridge.snapshot()[2],0)
        self.assertFalse(desktop.bridge.action("open"))

    def test_stop_before_bind(self):
        async def engine(args,bridge):
            stop=asyncio.Event();loop=asyncio.get_running_loop()
            bridge.bind(loop,stop,lambda _:None,threading.Event())
            await asyncio.wait_for(stop.wait(),.5)
            return 0
        desktop=DesktopSession(DesktopOptions(),engine)
        desktop.stop();desktop.start();desktop.thread.join(2)
        self.assertEqual(desktop.bridge.snapshot()[2],0)


class ActualSessionBridgeTests(unittest.TestCase):
    def test_reuse_engine_start_toggle_and_cleanup(self):
        from main import session
        adb=Mock();adb.serial="PHONE";adb.details.return_value=("Test phone",(1280,720))
        adb.display_url.return_value="http://localhost:8443";adb.run.return_value="device"
        adb.close.return_value=True
        display=Mock()
        target=Monitor(r"\\.\DISPLAY2",2,(1920,0,3200,720),False,"Virtual Display Driver","ROOT\\MTTVDD")
        display.start.return_value=target;display.close.return_value=True
        capture=Mock();capture.error=None;capture.telemetry.return_value=None
        capture.encoder_name="h264_nvenc";capture.input_format="bgra";capture.close.return_value=True
        audio=Mock();audio.error=None;audio.close.return_value=True
        server=Mock();server.start=AsyncMock();server.stop=AsyncMock()
        with patch("main.ADB",return_value=adb),patch("main.VirtualDisplay",return_value=display), \
             patch("main.StreamServer",return_value=server),patch("main.dpi_awareness"), \
             patch("windows_capture.Capture",return_value=capture),patch("windows_audio.Audio",return_value=audio), \
             patch("main.signal.signal") as signal_call:
            desktop=DesktopSession(DesktopOptions(),session).start()
            try:
                self.assertTrue(wait_for(lambda:desktop.bridge.snapshot()[0]=="running"))
                self.assertTrue(desktop.bridge.action("audio"))
                self.assertTrue(wait_for(lambda:bool(desktop.bridge.snapshot()[1].audio_enabled)))
                self.assertTrue(desktop.bridge.action("open"))
                self.assertTrue(wait_for(lambda:adb.open.call_count>=2))
            finally:
                desktop.stop();desktop.thread.join(4)
            self.assertEqual(desktop.bridge.snapshot()[2],0)
            signal_call.assert_not_called()  # Python signals are main-thread only
            display.close.assert_called_once()
            capture.close.assert_called_once()
            adb.close.assert_called_once()
            server.stop.assert_awaited_once()

    def test_pre_stopped_real_session_does_not_touch_adb(self):
        from main import session
        with patch("main.ADB") as adb,patch("main.dpi_awareness"):
            desktop=DesktopSession(DesktopOptions(),session)
            desktop.stop();desktop.start();desktop.thread.join(2)
            adb.assert_not_called()
            self.assertEqual(desktop.bridge.snapshot()[2],0)
