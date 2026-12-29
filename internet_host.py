"""Outbound-only Windows relay transport; reuses the USB streaming engine."""
import asyncio
import hashlib
import secrets
import time

import aiohttp
from aiohttp import WSMsgType
from internet_relay import origin_url, validate_secret, PAIR_TTL
from streaming_server import StreamServer

class InternetStreamServer(StreamServer):
    def __init__(self,origin,secret,keyframe,state,log=print,*,test_loopback=False,pair_ttl=PAIR_TTL):
        super().__init__(0,keyframe,lambda:None,state,log)
        self.origin=origin_url(origin,test_loopback=test_loopback)
        self.secret=validate_secret(secret)
        self.sid=secrets.token_urlsafe(16)
        self.token=secrets.token_urlsafe(32)
        self.pair_ttl=pair_ttl
        self.http=None
        self.transport=None
        self.task=None
        self.error=None
        self.finished=False
        self.connected_at=None
        self.approval=asyncio.Event()

    def display_url(self,renderer="auto",decoder="hw"):
        from streaming_server import PROFILES
        if f"{renderer}-{decoder}" not in PROFILES:
            raise ValueError("Invalid playback profile")
        # Fragment is not transmitted in HTTP requests or normal proxy logs.
        return f"{self.origin}/join/{self.sid}?profile={renderer}-{decoder}#{self.token}"

    async def start(self):
        self.loop=asyncio.get_running_loop()
        self.http=aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),trust_env=False)
        try:
            # aiohttp performs standard CA/hostname verification for HTTPS.
            url=self.origin.replace("https://","wss://").replace("http://","ws://")+f"/host/{self.sid}"
            self.transport=await self.http.ws_connect(url,headers={"Authorization":"Bearer "+self.secret},
                                                     heartbeat=15,compress=0,max_msg_size=4096)
            await self.transport.send_str(hashlib.sha256(self.token.encode("ascii")).hexdigest())
            msg=await self.transport.receive(timeout=5)
            if msg.type!=WSMsgType.TEXT or msg.data!="relay:registered":
                raise RuntimeError("Relay registration rejected")
        except Exception:
            await self.stop()
            raise RuntimeError("Could not register with relay. Verify HTTPS certificate, relay URL, secret and that no session is running.") from None
        self.task=asyncio.create_task(self._run(),name="internet-viewer")

    async def _run(self):
        try:
            msg=await self.transport.receive(timeout=self.pair_ttl)
            if msg.type!=WSMsgType.TEXT or msg.data!="relay:viewer-connected":
                raise RuntimeError("Relay disconnected before pairing")
            self.connected_at=time.monotonic()
            self.state.remote_pending=True
            self.log("Viewer paired. Local approval required within 30 seconds.")
            await self.serve_viewer(self.transport,"Internet",approval=self.approval)
        except asyncio.TimeoutError:
            self.error="Private pairing link expired; start a new session."
        except Exception:
            if not self.stopped:
                self.error="Internet relay connection ended."
        finally:
            self.state.remote_pending=False
            self.finished=True

    def approve(self):
        if self.state.remote_pending and not self.stopped:
            self.state.remote_pending=False
            self.approval.set()
            return True
        return False

    async def stop(self):
        self.stopped=True
        try:
            await super().stop()
        finally:
            if self.transport is not None and not self.transport.closed:
                await self.transport.close()
            if self.task is not None:
                self.task.cancel()
                await asyncio.gather(self.task,return_exceptions=True)
                self.task=None
            if self.http is not None:
                await self.http.close()
                self.http=None
            self.secret=""
            self.token=""
