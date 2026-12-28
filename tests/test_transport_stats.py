"""Optional client diagnostics must never change or interrupt binary streaming."""
import asyncio
import threading
import unittest
import aiohttp
from streaming_server import StreamServer, browser_stats, packet
from adb_manager import ADB
from main import arguments
from tui import DisplayState


class PlaybackProfileTests(unittest.TestCase):
    def test_profile_and_default_url(self):
        adb = ADB("fake-adb")
        adb.port = 8443
        self.assertEqual(adb.display_url(),"http://localhost:8443")
        self.assertEqual(adb.display_url("canvas","sw"),"http://localhost:8443/?profile=canvas-sw")
        args = arguments(["--phone-renderer","canvas","--phone-decoder","sw"])
        self.assertEqual((args.phone_renderer,args.phone_decoder),("canvas","sw"))
        with self.assertRaises(ValueError):
            adb.display_url("canvas;other","hw")


class StatsParsingTests(unittest.TestCase):
    def test_valid_and_invalid(self):
        self.assertEqual(browser_stats('stats:[59.9,59,58,3,1,"hw"]'),(59.9,59,58,3,1,"hw"))
        self.assertEqual(browser_stats('stats:[59.9,59,58,3,1,"hw","native"]'),(59.9,59,58,3,1,"hw","native"))
        self.assertIsNone(browser_stats('stats:[60,60,60,1,0,"hw","unknown"]'))
        for bad in ("stats:", "stats:{}", 'stats:[true,1,1,1,1,"hw"]',
                    'stats:[NaN,1,1,1,1,"hw"]', 'stats:[-1,1,1,1,1,"hw"]',
                    'stats:[1,1,1,1,1,"unknown"]', "stats:"+"9"*300):
            self.assertIsNone(browser_stats(bad))


class TransportStatsTests(unittest.IsolatedAsyncioTestCase):
    async def test_metrics_and_unchanged_binary(self):
        state = DisplayState()
        key = threading.Event()
        server = StreamServer(0,key,lambda: None,state,lambda _: None)
        await server.start()
        try:
            url = f"http://127.0.0.1:{server.port}"
            async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as http:
                async with http.get(url+f"/pair/{server.token}/auto-hw") as response:
                    await response.read()
                async with http.ws_connect(url+"/ws",origin=url) as ws:
                    self.assertEqual(await ws.receive_str(),"audio:off")
                    await ws.send_str('stats:[60,59,58,2,1,"hw"]')
                    for _ in range(20):
                        if state.browser_stats:
                            break
                        await asyncio.sleep(.01)
                    self.assertEqual(state.browser_stats,(60,59,58,2,1,"hw"))
                    for i in range(10):
                        kind = 1 if i == 0 else 0
                        server.publish(kind,i,b"frame")
                        self.assertEqual(await asyncio.wait_for(ws.receive_bytes(),2),packet(kind,i,b"frame"))
                    server.stat_time -= 1
                    server.telemetry()
                    self.assertEqual(state.frames_sent,10)
                    self.assertEqual(state.transport_stats[-2:],(0,0))
                    await ws.send_str("keyframe")
                    self.assertEqual(await ws.receive_str(),"audio:off")
                    self.assertEqual(server.key_requests,1)
                    server.browser_at -= 5
                    server.telemetry()
                    self.assertIsNone(state.browser_stats)
        finally:
            await server.stop()
