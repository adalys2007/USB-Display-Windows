"""Original USB-Display WebSocket protocol, loopback-only, bounded latency."""
import asyncio
from collections import deque
import hmac
import json
import math
from pathlib import Path
import secrets
import struct
import threading
import time

from aiohttp import web, WSMsgType
from windows_input import parse_contacts

FRAME_HEADER = struct.Struct("<BQ")
PKT_VIDEO_DELTA, PKT_VIDEO_KEY, PKT_AUDIO_OPUS = range(3)
COOKIE = "usb_display_session"
PROFILES = {f"{r}-{d}" for r in ("auto","native","canvas","gl","raf") for d in ("hw","auto","sw")}

def valid_token(candidate, expected):
    return isinstance(candidate, str) and candidate.isascii() and hmac.compare_digest(candidate, expected)

def pairing_url(port, token, renderer="auto", decoder="hw", host="localhost"):
    profile = f"{renderer}-{decoder}"
    if profile not in PROFILES or not token.isascii() or not token or any(
        c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-" for c in token
    ):
        raise ValueError("Invalid pairing parameters")
    return f"http://{host}:{port}/pair/{token}/{profile}"



def browser_stats(message):
    """Optional diagnostics over text; the binary packet format is unchanged."""
    if not message.startswith("stats:") or len(message) > 256:
        return None
    try:
        values = json.loads(message[6:])
        if not isinstance(values, list) or len(values) not in (6, 7):
            return None
        numbers, mode = values[:5], values[5]
        if any(type(n) not in (int,float) or not math.isfinite(n) or not 0 <= n <= 10000
               for n in numbers):
            return None
        if mode not in ("hw", "auto", "sw"):
            return None
        if len(values) == 7:
            if values[6] not in ("native", "canvas", "gl", "raf"):
                return None
            return (*numbers, mode, values[6])
        return (*numbers, mode)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None



def packet(kind, timestamp, payload):
    if kind not in (0,1,2) or not payload:
        raise ValueError("Invalid packet")
    return FRAME_HEADER.pack(kind,timestamp)+payload


class StreamServer:
    def __init__(self,port,keyframe,fullscreen,state,log=print):
        self.port,self.keyframe,self.fullscreen,self.state,self.log = port,keyframe,fullscreen,state,log
        self.token = secrets.token_urlsafe(24)
        self.runner = self.ws = self.loop = self.queue = None
        self.wait_key = True
        self.audio = False
        self.stopped = False
        self.lock = threading.Lock()
        self.ingress = deque(maxlen=32)
        self.drain_pending = False
        self.last_fullscreen = 0.
        self.bytes = self.frames = 0
        self.audio_packets_sent = 0
        self.stat_time = time.monotonic()
        self.ingress_drops = self.queue_drops = self.key_requests = 0
        self.send_seconds = self.send_peak = 0.
        self.send_calls = self.queue_peak = 0
        self.browser_at = 0.
        self.touch = None

    def set_touch(self, controller):
        previous = self.touch
        if previous is not None and previous is not controller:
            previous.cancel()
        self.touch = controller
        self.state.touch_enabled = controller is not None
        if self.queue is not None:
            if self.queue.full():
                self._drop_video_chain()
            self.queue.put_nowait("input:touch" if controller else "input:off")

    @property
    def hosts(self):
        return {f"localhost:{self.port}",f"127.0.0.1:{self.port}"}

    async def start(self):
        self.loop = asyncio.get_running_loop()
        app = web.Application()
        app.router.add_get("/", self.index)
        app.router.add_get("/pair/{token}/{profile}", self.pair)
        app.router.add_get("/ws", self.websocket)
        self.runner = web.AppRunner(app,access_log=None,shutdown_timeout=2)
        await self.runner.setup()
        site = web.TCPSite(self.runner,"127.0.0.1",self.port)
        await site.start()
        if self.port == 0: # tests only
            self.port = self.runner.addresses[0][1]

    async def pair(self,request):
        profile = request.match_info["profile"]
        if (self.stopped or request.host not in self.hosts or profile not in PROFILES
                or not valid_token(request.match_info["token"], self.token)):
            raise web.HTTPForbidden()
        # Redirect immediately to a URL that does not contain the session key.
        response = web.HTTPSeeOther(location="/?profile="+profile,headers={
            "Cache-Control":"no-store","Referrer-Policy":"no-referrer"})
        response.set_cookie(COOKIE,self.token,httponly=True,samesite="Strict",path="/")
        raise response

    async def index(self,request):
        if (self.stopped or request.host not in self.hosts
                or not valid_token(request.cookies.get(COOKIE,""),self.token)):
            raise web.HTTPForbidden(text="Open USB-Display from the Windows application again.")
        response = web.Response(text=Path(__file__).with_name("index.html").read_text(encoding="utf-8"),
            content_type="text/html",headers={"X-Frame-Options":"DENY","X-Content-Type-Options":"nosniff",
                "Referrer-Policy":"no-referrer","Cache-Control":"no-store",
                "Content-Security-Policy":f"default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; media-src 'self' blob:; connect-src 'self' ws://localhost:{self.port} ws://127.0.0.1:{self.port}; frame-ancestors 'none'"})
        return response

    async def websocket(self,request):
        if (self.stopped or request.host not in self.hosts or request.headers.get("Origin") not in {"http://"+h for h in self.hosts}
            or not valid_token(request.cookies.get(COOKIE,""),self.token)):
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(max_msg_size=4096,heartbeat=15,compress=False)
        await ws.prepare(request)
        return await self.serve_viewer(ws, request.remote or "-")

    async def serve_viewer(self, ws, client_label, approval=None):
        """Common authorized viewer lifecycle for USB and the outbound relay."""
        if self.ws is not None and not self.ws.closed:
            await ws.close(code=4009,message=b"Another device is already connected")
            return ws
        self.ws = ws
        q = asyncio.Queue(maxsize=24)
        def activate():
            self.queue = q
            self.wait_key = True
            self.last_fullscreen = 0
            self.state.client_connected = True
            self.state.browser_stats = None
            self.browser_at = 0.
            self.state.client_ip = client_label
            self.keyframe.set()
            self.log("Android browser connected")
        if approval is None:
            activate()
        async def writer():
            try:
                if approval is not None:
                    # No queue, audio, video or input until the host approves.
                    await asyncio.wait_for(approval.wait(),30)
                    if self.stopped or ws.closed:
                        return
                    activate()
                await ws.send_str("audio:on" if self.audio else "audio:off")
                if self.touch is not None:
                    await ws.send_str("input:touch")
                while not ws.closed:
                    item = await q.get()
                    # Python 3.11+: avoid allocating another task for every
                    # packet. This keeps sends bounded without extra scheduler hops.
                    started = time.monotonic()
                    async with asyncio.timeout(2):
                        if isinstance(item,str):
                            await ws.send_str(item)
                        else:
                            await ws.send_bytes(item)
                    if not isinstance(item,str):
                        kind = item[0]
                        if kind != 2:
                            duration = time.monotonic()-started
                            self.send_seconds += duration
                            self.send_peak = max(self.send_peak, duration)
                            self.send_calls += 1
                            self.frames += 1
                            self.state.frames_sent += 1
                        else:
                            self.audio_packets_sent += 1
                        self.bytes += len(item)
            except (Exception, asyncio.CancelledError):
                if not ws.closed:
                    await ws.close()
        writer_task = asyncio.create_task(writer())
        allowance = 300.
        received_at = time.monotonic()
        last_key_request = float("-inf")
        try:
            async for msg in ws:
                if approval is not None and not self.state.client_connected:
                    continue
                now = time.monotonic()
                allowance = min(300., allowance + (now-received_at)*300)
                received_at = now
                if allowance < 1:
                    await ws.close(code=1008,message=b"Input rate exceeded")
                    break
                allowance -= 1
                if msg.type == WSMsgType.TEXT:
                    if msg.data == "keyframe" and now-last_key_request >= .25:
                        last_key_request = now
                        self.key_requests += 1
                        self._drop_video_chain()
                    elif msg.data.startswith("stats:"):
                        stats = browser_stats(msg.data)
                        if stats is not None:
                            self.state.browser_stats = stats
                            self.browser_at = time.monotonic()
                    elif msg.data.startswith("touch:") and self.touch is not None and not self.stopped:
                        if msg.data == "touch:cancel":
                            self.touch.cancel()
                        else:
                            contacts = parse_contacts(msg.data)
                            if contacts is not None:
                                self.touch.submit(contacts)
                    elif msg.data == "need_fullscreen" and self.touch is None:
                        now = time.monotonic()
                        if now-self.last_fullscreen > 2:
                            self.last_fullscreen = now
                            self.fullscreen()
        finally:
            writer_task.cancel()
            await asyncio.gather(writer_task,return_exceptions=True)
            if self.ws is ws:
                if self.touch is not None:
                    self.touch.cancel()
                self.ws = self.queue = None
                self.state.client_connected = False
                self.state.client_ip = "-"
                self.state.browser_stats = None
            self.log("Android browser disconnected")
        return ws

    def publish(self,kind,timestamp,payload):
        if self.stopped or self.loop is None:
            return
        encoded = packet(kind,timestamp,payload)
        with self.lock:
            if len(self.ingress) == self.ingress.maxlen:
                if kind == 2:
                    return
                self.ingress_drops += sum(item is not None and item[0] != 2 for item in self.ingress)
                self.ingress.clear()
                self.ingress.append(None) # mark discontinuity before next packet
            self.ingress.append(encoded)
            if self.drain_pending:
                return
            self.drain_pending = True
        try:
            self.loop.call_soon_threadsafe(self._drain)
        except RuntimeError:
            pass

    def _drop_video_chain(self):
        if self.queue:
            while not self.queue.empty():
                item = self.queue.get_nowait()
                if isinstance(item, bytes) and item[0] != 2:
                    self.queue_drops += 1
        self.wait_key = True
        self.keyframe.set()
        if self.queue:
            self.queue.put_nowait("audio:on" if self.audio else "audio:off")
            if self.touch is not None:
                self.queue.put_nowait("input:touch")

    def _drain(self):
        with self.lock:
            batch = list(self.ingress)
            self.ingress.clear()
            self.drain_pending = False
        if self.queue is None or self.stopped:
            return
        for encoded in batch:
            if encoded is None:
                self._drop_video_chain()
                continue
            kind = encoded[0]
            if kind == 2 and not self.audio:
                continue
            if self.queue.full():
                if kind == 2: continue
                self._drop_video_chain()
            if kind == 0 and self.wait_key:
                self.queue_drops += 1
                continue
            if kind == 1:
                self.wait_key = False
            self.queue.put_nowait(encoded)
            self.queue_peak = max(self.queue_peak, self.queue.qsize())

    def set_audio(self,enabled):
        self.audio = bool(enabled)
        if self.queue is not None:
            if self.queue.full():
                self._drop_video_chain()
            else:
                self.queue.put_nowait("audio:on" if self.audio else "audio:off")

    def telemetry(self):
        now = time.monotonic()
        elapsed = now-self.stat_time
        if elapsed >= 1:
            self.state.live_fps = self.frames/elapsed
            self.state.throughput_mbps = self.bytes*8/elapsed/1_000_000
            self.frames = self.bytes = 0
            self.state.transport_stats = (self.queue_peak,
                self.send_seconds*1000/max(1,self.send_calls), self.send_peak*1000,
                self.ingress_drops + self.queue_drops, self.key_requests)
            self.send_seconds = self.send_peak = 0.
            self.send_calls = self.queue_peak = 0
            self.stat_time = now
        if self.state.browser_stats is not None and now - self.browser_at > 4:
            self.state.browser_stats = None

    async def stop(self):
        self.stopped = True
        if self.touch is not None:
            self.touch.cancel()
        if self.ws is not None and not self.ws.closed:
            try:
                await asyncio.wait_for(self.ws.send_str("shutdown"),1)
                await asyncio.wait_for(self.ws.close(),2)
            except Exception:
                pass
        if self.runner:
            await self.runner.cleanup()
            self.runner = None
