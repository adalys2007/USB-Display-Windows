"""Regression coverage for local-only per-session pairing and control safety."""
import asyncio
import threading
import unittest
import aiohttp
from streaming_server import StreamServer, pairing_url, COOKIE
from tui import DisplayState

class PairingTests(unittest.IsolatedAsyncioTestCase):
    async def test_pairing_and_session_rotation(self):
        server=StreamServer(0,threading.Event(),lambda:None,DisplayState(),lambda _:None)
        await server.start()
        base=f"http://127.0.0.1:{server.port}"
        try:
            async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as client:
                for url in (base,base+"/pair/wrong/auto-hw",base+f"/pair/{server.token}/invalid"):
                    async with client.get(url) as response:
                        self.assertEqual(response.status,403)
                        self.assertNotIn(COOKIE,response.cookies)
                with self.assertRaises(aiohttp.WSServerHandshakeError):
                    await client.ws_connect(base+"/ws",origin=base)
                url=pairing_url(server.port,server.token,"native","hw",host="127.0.0.1")
                async with client.get(url,allow_redirects=False) as response:
                    self.assertEqual(response.status,303)
                    self.assertEqual(response.headers["Location"],"/?profile=native-hw")
                    self.assertTrue(response.cookies[COOKIE]["httponly"])
                    self.assertEqual(response.cookies[COOKIE]["samesite"],"Strict")
                async with client.get(base) as response:
                    self.assertEqual(response.status,200)
                    self.assertEqual(response.headers["Cache-Control"],"no-store")
                async with client.get(base,headers={"Host":"attacker.invalid"}) as response:
                    self.assertEqual(response.status,403)
                for origin in ("https://example.com",None):
                    with self.assertRaises(aiohttp.WSServerHandshakeError):
                        await client.ws_connect(base+"/ws",origin=origin)
                async with client.ws_connect(base+"/ws",origin=base) as ws:
                    self.assertEqual(await ws.receive_str(),"audio:off")
                    for _ in range(20):
                        await ws.send_str("keyframe")
                    await asyncio.sleep(.05)
                    self.assertEqual(server.key_requests,1)
                old=server.token
                server.token=StreamServer(0,threading.Event(),lambda:None,DisplayState()).token
                self.assertNotEqual(old,server.token)
                async with client.get(base) as response:
                    self.assertEqual(response.status,403)
                with self.assertRaises(aiohttp.WSServerHandshakeError):
                    await client.ws_connect(base+"/ws",origin=base)
        finally:
            await server.stop()
