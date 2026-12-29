"""Real loopback integration of the outbound transport, relay and viewer."""
import asyncio
import hashlib
import json
import secrets
import socket
import shutil
import ssl
import subprocess
import tempfile
from pathlib import Path
import threading
import unittest
from urllib.parse import urlsplit
from unittest.mock import Mock, patch

import aiohttp
from aiohttp import web
from internet_host import InternetStreamServer
from internet_relay import Relay, origin_url
from streaming_server import packet
from tui import DisplayState
from main import arguments
from desktop_controller import DesktopOptions, save_options, load_options

class InternetConfigTests(unittest.TestCase):
    def test_https_only(self):
        self.assertEqual(origin_url("https://display.example.org/"),"https://display.example.org")
        for bad in ("http://example.org","ws://example.org","https://x:y@example.org",
                    "https://example.org/path","https://example.org?x=1","https://example.org#x",
                    "https://example.org:0"):
            with self.assertRaises(ValueError): origin_url(bad)
        opts=DesktopOptions(internet_relay="https://display.example.org",relay_secret=secrets.token_urlsafe(32))
        args=opts.arguments()
        self.assertEqual(args.internet_relay,opts.internet_relay)
        self.assertTrue(args.no_tui)
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            file=Path(d)/"settings.json"
            save_options(opts,file)
            self.assertNotIn(opts.relay_secret,file.read_text())
            self.assertNotIn(opts.internet_relay,file.read_text())
            self.assertFalse(load_options(file).internet_relay)

class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        sock=socket.socket()
        sock.bind(("127.0.0.1",0))
        self.origin=f"http://127.0.0.1:{sock.getsockname()[1]}"
        self.secret=secrets.token_urlsafe(32)
        self.relay=Relay(self.origin,self.secret,test_loopback=True,pair_ttl=5)
        self.runner=web.AppRunner(self.relay.application(),access_log=None)
        await self.runner.setup()
        await web.SockSite(self.runner,sock).start()
        self.http=aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True,treat_as_secure_origin=self.origin))
        self.state=DisplayState()
        self.key=threading.Event()
        self.host=InternetStreamServer(self.origin,self.secret,self.key,self.state,lambda _:None,test_loopback=True,pair_ttl=5)
        await self.host.start()

    async def asyncTearDown(self):
        await self.host.stop()
        await self.http.close()
        await self.runner.cleanup()

    async def pair(self):
        u=urlsplit(self.host.display_url("native","hw"))
        response=await self.http.post(self.origin+u.path,
            json={"token":u.fragment,"profile":"native-hw"},headers={"Origin":self.origin})
        self.assertEqual(response.status,200)
        self.assertTrue(response.cookies["usb_remote"]["secure"])
        self.assertTrue(response.cookies["usb_remote"]["httponly"])
        self.assertEqual(response.cookies["usb_remote"]["samesite"],"Strict")
        body=await response.json()
        return body["path"]

    async def test_authentication_and_binary_roundtrip(self):
        path=f"/join/{self.host.sid}"
        view=f"/view/{self.host.sid}/"
        async with self.http.get(self.origin+view) as r:
            self.assertEqual(r.status,403)
        for headers,token in (({"Origin":self.origin},"wrong"),
                             ({"Origin":"https://evil.example"},self.host.token),
                             ({},self.host.token)):
            async with self.http.post(self.origin+path,json={"token":token,"profile":"auto-hw"},headers=headers) as r:
                self.assertEqual(r.status,403)
        with self.assertRaises(aiohttp.WSServerHandshakeError):
            await self.http.ws_connect(self.origin+f"/host/{secrets.token_urlsafe(16)}",
                                      headers={"Authorization":"Bearer "+secrets.token_urlsafe(32)})
        with self.assertRaises(aiohttp.WSServerHandshakeError):
            await self.http.ws_connect(self.origin+f"/host/{secrets.token_urlsafe(16)}",
                                      headers={"Authorization":"Bearer "+self.secret})
        # Before pairing, no stream is sent; no local host listener is created.
        self.assertIsNone(self.host.runner)
        self.assertFalse(self.state.client_connected)
        joined=await self.pair()
        self.assertEqual(joined,view+"?profile=native-hw")
        async with self.http.get(self.origin+joined) as r:
            self.assertEqual(r.status,200)
            self.assertIn("VideoDecoder",await r.text())
        async with self.http.post(self.origin+path,json={"token":self.host.token,"profile":"auto-hw"},
                                  headers={"Origin":self.origin}) as r:
            self.assertEqual(r.status,403)
        with self.assertRaises(aiohttp.WSServerHandshakeError):
            await self.http.ws_connect(self.origin+view+"ws",origin="https://evil.example")
        ws=await self.http.ws_connect(self.origin+view+"ws",origin=self.origin)
        for _ in range(50):
            if self.state.remote_pending:break
            await asyncio.sleep(.01)
        self.assertTrue(self.state.remote_pending)
        self.assertFalse(self.state.client_connected)
        self.assertIsNone(self.host.queue)
        # No input or media accepted prior to explicit local approval.
        controller=Mock()
        self.host.set_touch(controller)
        await ws.send_str("touch:[[1,0.5,0.5]]")
        self.host.publish(1,1,b"private-before-approval")
        await asyncio.sleep(.03)
        controller.submit.assert_not_called()
        self.host.set_touch(None)
        self.assertTrue(self.host.approve())
        self.assertEqual(await asyncio.wait_for(ws.receive_str(),2),"audio:off")
        self.assertTrue(self.state.client_connected)
        with self.assertRaises(aiohttp.WSServerHandshakeError):
            await self.http.ws_connect(self.origin+view+"ws",origin=self.origin)
        self.host.publish(0,1,b"not-yet-key")
        self.host.publish(1,2,b"video")
        self.assertEqual(await asyncio.wait_for(ws.receive_bytes(),2),packet(1,2,b"video"))
        self.host.set_audio(True)
        self.assertEqual(await asyncio.wait_for(ws.receive_str(),2),"audio:on")
        self.host.publish(2,3,b"audio")
        self.assertEqual(await asyncio.wait_for(ws.receive_bytes(),2),packet(2,3,b"audio"))
        controller=Mock()
        self.host.set_touch(controller)
        self.assertEqual(await asyncio.wait_for(ws.receive_str(),2),"input:touch")
        await ws.send_str("touch:[[1,0.5,0.5]]")
        for _ in range(50):
            if controller.submit.called:break
            await asyncio.sleep(.01)
        self.assertTrue(controller.submit.called)
        await ws.close()
        for _ in range(100):
            if self.host.finished:break
            await asyncio.sleep(.02)
        self.assertTrue(self.host.finished)
        self.assertFalse(self.state.client_connected)
        controller.cancel.assert_called()
        self.assertIsNone(self.relay.session)

    async def test_disconnect_before_local_approval(self):
        await self.pair()
        ws=await self.http.ws_connect(self.origin+f"/view/{self.host.sid}/ws",origin=self.origin)
        for _ in range(50):
            if self.state.remote_pending:break
            await asyncio.sleep(.01)
        self.assertTrue(self.state.remote_pending)
        await ws.close()
        for _ in range(100):
            if self.host.finished:break
            await asyncio.sleep(.01)
        self.assertTrue(self.host.finished)
        self.assertFalse(self.state.remote_pending)
        self.assertFalse(self.state.client_connected)
        self.assertIsNone(self.host.queue)

    async def test_session_engine_without_adb(self):
        from desktop_controller import SessionBridge
        from main import session
        from types import SimpleNamespace
        await self.host.stop()
        for _ in range(100):
            if self.relay.session is None:break
            await asyncio.sleep(.01)
        opts=DesktopOptions(internet_relay="https://relay.example.org",relay_secret=self.secret)
        args=opts.arguments()
        bridge=SessionBridge()
        display=Mock()
        display.start.return_value=SimpleNamespace(name="TEST-VIRTUAL")
        display.close.return_value=True
        capture=Mock(error=None,encoder_name="h264_nvenc",input_format="bgra")
        capture.telemetry.return_value=None
        capture.close.return_value=True
        audio=Mock(error=None)
        audio.close.return_value=True
        # Real outbound network transport with only native Windows boundaries mocked.
        def backend(origin,secret,key,state,log):
            return InternetStreamServer(self.origin,secret,key,state,log,test_loopback=True,pair_ttl=5)
        with patch("main.ADB",side_effect=AssertionError("Internet must not use ADB")) as adb, \
             patch("main.dpi_awareness"),patch("main.VirtualDisplay",return_value=display), \
             patch("windows_capture.Capture",return_value=capture),patch("windows_audio.Audio",return_value=audio), \
             patch("internet_host.InternetStreamServer",side_effect=backend):
            # Save the class before patch to avoid recursive constructor mocks.
            task=asyncio.create_task(session(args,bridge))
            try:
                for _ in range(150):
                    if task.done() or bridge.snapshot()[0]=="running":break
                    await asyncio.sleep(.01)
                phase,state,_=bridge.snapshot()
                self.assertEqual(phase,"running")
                self.assertEqual(state.transport_mode,"Internet")
                self.assertTrue(state.monitor_active)
                self.assertFalse(state.adb_tunnel)
                url=urlsplit(state.pairing_url)
                async with self.http.post(self.origin+url.path,headers={"Origin":self.origin},
                    json={"token":url.fragment,"profile":"auto-hw"}) as r:
                    self.assertEqual(r.status,200)
                    view=(await r.json())["path"].split("?")[0]
                ws=await self.http.ws_connect(self.origin+view+"ws",origin=self.origin)
                for _ in range(100):
                    if bridge.snapshot()[1].remote_pending:break
                    await asyncio.sleep(.02)
                self.assertTrue(bridge.snapshot()[1].remote_pending)
                self.assertTrue(bridge.action("approve"))
                self.assertEqual(await asyncio.wait_for(ws.receive_str(),2),"audio:off")
                await ws.close()
                self.assertEqual(await asyncio.wait_for(task,3),0)
            finally:
                bridge.stop()
                if not task.done():await asyncio.wait_for(task,3)
            adb.assert_not_called()
            display.close.assert_called_once()
            capture.close.assert_called_once()

    async def test_expiry_and_host_disconnect(self):
        self.relay.session.expires=0
        async with self.http.post(self.origin+f"/join/{self.host.sid}",
            json={"token":self.host.token,"profile":"auto-hw"},headers={"Origin":self.origin}) as r:
            self.assertEqual(r.status,403)
        await self.host.stop()
        for _ in range(100):
            if self.relay.session is None:break
            await asyncio.sleep(.02)
        self.assertIsNone(self.relay.session)

@unittest.skipUnless(shutil.which("openssl"),"OpenSSL needed for temporary TLS test certificate")
class TLSRelayTests(unittest.IsolatedAsyncioTestCase):
    async def test_tls_rejects_untrusted_and_accepts_test_ca(self):
        # Ephemeral certificate: no production certificate or key is committed.
        with tempfile.TemporaryDirectory() as tmp:
            cert,key=Path(tmp)/"test.crt",Path(tmp)/"test.key"
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes",
                "-keyout",str(key),"-out",str(cert),"-days","1","-subj","/CN=localhost",
                "-addext","subjectAltName=IP:127.0.0.1"],check=True,capture_output=True)
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert,key)
            sock=socket.socket()
            sock.bind(("127.0.0.1",0))
            origin=f"https://127.0.0.1:{sock.getsockname()[1]}"
            secret=secrets.token_urlsafe(32)
            relay=Relay(origin,secret,pair_ttl=5)
            runner=web.AppRunner(relay.application(),access_log=None)
            await runner.setup()
            await web.SockSite(runner,sock,ssl_context=ctx).start()
            untrusted=InternetStreamServer(origin,secret,threading.Event(),DisplayState(),lambda _:None)
            host=None
            try:
                # Standard certificate verification must not permit an untrusted certificate.
                with self.assertRaisesRegex(RuntimeError,"Could not register"):
                    await untrusted.start()
                client_ctx=ssl.create_default_context(cafile=str(cert))
                client_factory=aiohttp.ClientSession
                def trusted_client(*args,**kwargs):
                    return client_factory(*args,connector=aiohttp.TCPConnector(ssl=client_ctx),**kwargs)
                host=InternetStreamServer(origin,secret,threading.Event(),DisplayState(),lambda _:None,pair_ttl=5)
                with patch("internet_host.aiohttp.ClientSession",side_effect=trusted_client):
                    await host.start()
                async with client_factory(connector=aiohttp.TCPConnector(ssl=client_ctx),
                    cookie_jar=aiohttp.CookieJar(unsafe=True)) as browser:
                    url=urlsplit(host.display_url())
                    async with browser.post(origin+url.path,json={"token":url.fragment,"profile":"auto-hw"},
                                            headers={"Origin":origin}) as r:
                        self.assertEqual(r.status,200)
                        view=(await r.json())["path"].split("?")[0]
                    ws=await browser.ws_connect(origin+view+"ws",origin=origin)
                    for _ in range(100):
                        if host.state.remote_pending:break
                        await asyncio.sleep(.01)
                    self.assertTrue(host.approve())
                    self.assertEqual(await asyncio.wait_for(ws.receive_str(),2),"audio:off")
                    host.publish(1,1,b"tls-video")
                    self.assertEqual(await asyncio.wait_for(ws.receive_bytes(),2),packet(1,1,b"tls-video"))
                    await ws.close()
            finally:
                await untrusted.stop()
                if host:await host.stop()
                await runner.cleanup()

if __name__=="__main__":
    unittest.main()
