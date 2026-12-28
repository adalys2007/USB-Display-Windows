import asyncio
import base64
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

import aiohttp
import av
import numpy as np
from adb_manager import ADB, parse_devices
from encoder import H264Encoder, OpusEncoder, nals
from main import parse_resolution
from streaming_server import StreamServer, FRAME_HEADER, packet
from tui import DisplayState
from virtual_display import session_config, VirtualDisplay
from windows_display import Monitor, select_virtual


class ADBTests(unittest.TestCase):
    def test_detection_and_serial(self):
        data = "List of devices attached\nUSB1 device usb:1-2 model:Phone\nUSB2 unauthorized usb:1-3\n192.168.1.5:5555 device model:WiFi\n"
        self.assertEqual([d.usb for d in parse_devices(data)],[True,True,False])
        adb = ADB("fake-adb")
        adb.run = Mock(return_value=data)
        self.assertEqual(adb.select(),"USB1")
        with self.assertRaises(RuntimeError):
            adb.select("USB2")
        with self.assertRaises(RuntimeError):
            adb.select("192.168.1.5:5555")

    def test_multiple_devices_requires_serial(self):
        adb = ADB("fake")
        adb.run = Mock(return_value="List of devices attached\nA device usb:1\nB device usb:2")
        with self.assertRaisesRegex(RuntimeError,"Multiple"):
            adb.select()
        self.assertEqual(adb.select("B"),"B")

    def test_reverse_rollback_and_no_rebind(self):
        adb = ADB("fake")
        commands = []
        def run(*args,**kw):
            commands.append(args)
            return "8" if args[:4]==("shell","settings","get","global") else ""
        adb.run = run
        adb.reverse(8443)
        adb.keep_awake()
        self.assertTrue(adb.close())
        self.assertIn(("reverse","--no-rebind","tcp:8443","tcp:8443"),commands)
        self.assertIn(("reverse","--remove","tcp:8443"),commands)
        self.assertIn(("shell","settings","put","global","stay_on_while_plugged_in","8"),commands)
        self.assertTrue(adb.close())

    def test_collision_refused(self):
        adb = ADB("fake")
        adb.run = Mock(return_value="UsbFfs tcp:8443 tcp:8443")
        with self.assertRaisesRegex(RuntimeError,"already exists"):
            adb.reverse(8443)
        self.assertFalse(adb.owns_reverse)


P = Monitor(r"\\.\DISPLAY1",1,(0,0,1920,1080),True,"GPU","PCI")
V = Monitor(r"\\.\DISPLAY2",2,(1920,0,3200,720),False,"Virtual Display Driver","ROOT\\MTTVDD")


class DisplayTests(unittest.TestCase):
    def test_resolution_and_config(self):
        self.assertIsNone(parse_resolution("auto"))
        self.assertEqual(parse_resolution("1280x720"),(1280,720))
        with self.assertRaises(Exception): parse_resolution("1279x720")
        root = ET.fromstring(session_config(b"<vdd_settings><gpu><friendlyname>old</friendlyname></gpu></vdd_settings>",1280,720,90))
        self.assertEqual(root.findtext("monitors/count"),"1")
        self.assertEqual(root.findtext("resolutions/resolution/width"),"1280")
        self.assertEqual(root.findtext("resolutions/resolution/refresh_rate"),"90")

    def test_select_only_new_virtual(self):
        self.assertEqual(select_virtual([P],[P,V]),V)
        with self.assertRaises(RuntimeError): select_virtual([P], [P])
        with self.assertRaises(RuntimeError): select_virtual([P,V], [P,V])
        clone = Monitor(V.name,2,P.rect,False,V.adapter,V.hardware)
        with self.assertRaises(RuntimeError): select_virtual([P],[P,clone])
        primary = Monitor(V.name,2,V.rect,True,V.adapter,V.hardware)
        with self.assertRaises(RuntimeError): select_virtual([P],[P,primary])

    def test_driver_transaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"vdd_settings.xml"
            original = b"<vdd_settings><test>keep</test></vdd_settings>"
            p.write_bytes(original)
            kernel = Mock()
            kernel.CreateMutexW.return_value=1
            kernel.GetLastError.return_value=0
            windll = Mock(kernel32=kernel)
            windll.shell32.IsUserAnAdmin.return_value=True
            with patch("virtual_display.ctypes.windll",windll,create=True), \
                 patch("virtual_display.find_adapter",return_value={"id":"ROOT\\DISPLAY\\0001","problem":22}), \
                 patch("virtual_display.config_path",return_value=p), \
                 patch("virtual_display.monitors",return_value=[P]), \
                 patch("virtual_display.snapshot_topology",return_value=(0,0,0,0)), \
                 patch("virtual_display.restore_topology") as restore, \
                 patch("virtual_display.wait_virtual",return_value=V), \
                 patch("virtual_display.refresh_rate",return_value=60), \
                 patch("virtual_display.set_mode"), \
                 patch("virtual_display.time.sleep"), \
                 patch("virtual_display.toggle_adapter") as toggle:
                display=VirtualDisplay(1280,720,30,lambda _:None)
                self.assertEqual(display.start(),V)
                self.assertNotEqual(p.read_bytes(),original)
                self.assertTrue(display.close())
                self.assertEqual(p.read_bytes(),original)
                self.assertEqual([c.args[1] for c in toggle.call_args_list],[True,False])
                restore.assert_called_once()
                self.assertFalse(display.backup.exists())

    def test_driver_failure_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"vdd_settings.xml"
            original = b"<vdd_settings/>"
            p.write_bytes(original)
            kernel=Mock()
            kernel.GetLastError.return_value=0
            windll=Mock(kernel32=kernel)
            windll.shell32.IsUserAnAdmin.return_value=True
            with patch("virtual_display.ctypes.windll",windll,create=True), \
                 patch("virtual_display.find_adapter",return_value={"id":"ROOT\\DISPLAY\\0001","problem":22}), \
                 patch("virtual_display.config_path",return_value=p), \
                 patch("virtual_display.monitors",return_value=[P]), \
                 patch("virtual_display.snapshot_topology",return_value=None), \
                 patch("virtual_display.toggle_adapter",side_effect=[RuntimeError("enable failed"),None]) as toggle:
                with self.assertRaisesRegex(RuntimeError,"enable failed"):
                    VirtualDisplay(1280,720,30,lambda _:None).start()
                self.assertEqual(p.read_bytes(),original)
                self.assertEqual([c.args[1] for c in toggle.call_args_list],[True,False])
                self.assertFalse((p.parent/"vdd_settings.usb-display-backup.json").exists())


class AudioSafetyTests(unittest.TestCase):
    def test_only_exact_playback_loopback(self):
        from windows_audio import playback_loopback
        sc=Mock()
        sc.default_speaker.return_value=Mock(id="speaker")
        device=Mock(id="speaker",isloopback=True)
        sc.get_microphone.return_value=device
        self.assertIs(playback_loopback(sc),device)
        sc.get_microphone.assert_called_once_with(id="speaker",include_loopback=True)

    def test_microphone_or_wrong_endpoint_rejected(self):
        from windows_audio import playback_loopback
        sc=Mock()
        sc.default_speaker.return_value=Mock(id="speaker")
        for device in (Mock(id="speaker",isloopback=False),Mock(id="mic",isloopback=True)):
            sc.get_microphone.return_value=device
            with self.assertRaisesRegex(RuntimeError,"Refusing capture"):
                playback_loopback(sc)


class CodecTests(unittest.TestCase):
    def test_binary_header(self):
        self.assertEqual(FRAME_HEADER.size,9)
        self.assertEqual(packet(1,0x0102030405060708,b"abc"),b"\x01\x08\x07\x06\x05\x04\x03\x02\x01abc")

    def test_h264_decode_and_forced_idr(self):
        enc=H264Encoder(320,240,30,800,"x264",lambda _:None)
        decoder=av.CodecContext.create("h264","r")
        kinds=[]
        decoded=[]
        for i in range(6):
            sample=np.full((240,320,4),i*25,dtype=np.uint8)
            for kind,ts,payload in enc.encode(sample,i in (0,3)):
                kinds.append(kind)
                if kind==1:
                    self.assertTrue({5,7,8}.issubset({n[0]&31 for n in nals(payload)}))
                decoded.extend(decoder.decode(av.Packet(payload)))
        decoded.extend(decoder.decode(None))
        self.assertEqual(kinds,[1,0,0,1,0,0])
        self.assertEqual(len(decoded),6)
        self.assertEqual((decoded[-1].width,decoded[-1].height),(320,240))
        enc.close()

    def test_raw_opus_stereo_20ms(self):
        enc=OpusEncoder()
        dec=av.CodecContext.create("opus","r")
        x=np.arange(960)/48000
        wave=np.column_stack([.1*np.sin(2*np.pi*440*x)]*2).astype(np.float32)
        packets=enc.encode(wave)+enc.encode(wave)
        self.assertEqual(len(packets),2)
        self.assertEqual(packets[1][1]-packets[0][1],20000)
        for kind,_,payload in packets:
            self.assertEqual(kind,2)
            frames=dec.decode(av.Packet(payload))
            self.assertEqual(frames[0].samples,960)
            self.assertEqual(frames[0].sample_rate,48000)
            self.assertEqual(len(frames[0].layout.channels),2)


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.state=DisplayState()
        self.key=threading.Event()
        self.server=StreamServer(0,self.key,lambda:None,self.state,lambda _:None)
        await self.server.start()
        self.url=f"http://127.0.0.1:{self.server.port}"
        self.http=aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))

    async def asyncTearDown(self):
        await self.http.close()
        await self.server.stop()

    async def connect(self):
        async with self.http.get(self.url+f"/pair/{self.server.token}/auto-hw") as r:
            self.assertEqual(r.status,200)
            self.assertIn("VideoDecoder",await r.text())
        return await self.http.ws_connect(self.url+"/ws",origin=self.url)

    async def test_origin_cookie_and_only_loopback(self):
        self.assertEqual(self.server.runner.addresses[0][0],"127.0.0.1")
        with self.assertRaises(aiohttp.WSServerHandshakeError):
            await self.http.ws_connect(self.url+"/ws",origin=self.url)
        async with self.http.get(self.url+f"/pair/{self.server.token}/auto-hw") as r: await r.read()
        with self.assertRaises(aiohttp.WSServerHandshakeError):
            await self.http.ws_connect(self.url+"/ws",origin="https://example.com")

    async def test_stream_audio_single_client_and_shutdown(self):
        ws=await self.connect()
        self.assertEqual(await ws.receive_str(),"audio:off")
        self.assertTrue(self.key.is_set())
        # Initial delta must not be transmitted before a keyframe.
        self.server.publish(0,10,b"drop")
        self.server.publish(1,11,b"IDR")
        self.server.publish(0,12,b"delta")
        self.assertEqual(await asyncio.wait_for(ws.receive_bytes(),2),packet(1,11,b"IDR"))
        self.assertEqual(await asyncio.wait_for(ws.receive_bytes(),2),packet(0,12,b"delta"))
        second=await self.http.ws_connect(self.url+"/ws",origin=self.url)
        await second.receive()
        self.assertEqual(second.close_code,4009)
        self.server.set_audio(True)
        self.assertEqual(await ws.receive_str(),"audio:on")
        self.server.publish(2,13,b"opus")
        self.assertEqual(await asyncio.wait_for(ws.receive_bytes(),2),packet(2,13,b"opus"))
        self.server.set_audio(False)
        self.assertEqual(await ws.receive_str(),"audio:off")
        self.key.clear()
        await ws.send_str("keyframe")
        await asyncio.sleep(.05)
        self.assertTrue(self.key.is_set())
        self.assertEqual(await ws.receive_str(),"audio:off")
        close_task=asyncio.create_task(self.server.stop())
        self.assertEqual(await asyncio.wait_for(ws.receive_str(),2),"shutdown")
        await ws.receive()
        await close_task

    async def test_backpressure_requires_new_idr(self):
        ws=await self.connect()
        await ws.receive_str()
        self.key.clear()
        for i in range(60):
            self.server.publish(0,i,b"delta")
        await asyncio.sleep(.05)
        self.assertTrue(self.key.is_set())
        self.server.publish(1,61,b"new-idr")
        # A control state message is sent on discontinuity.
        result=await asyncio.wait_for(ws.receive(),2)
        if result.type==aiohttp.WSMsgType.TEXT:
            result=await asyncio.wait_for(ws.receive(),2)
        self.assertEqual(result.data,packet(1,61,b"new-idr"))
        await ws.close()


if __name__ == "__main__":
    unittest.main()
