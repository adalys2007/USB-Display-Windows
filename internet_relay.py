"""Single-owner, opt-in Internet relay. Use behind an HTTPS reverse proxy.

No ADB or Windows API access; no disk persistence of session/media data.
TLS protects each hop; the operator of this relay must be trusted.
"""
import argparse
import asyncio
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import time
from urllib.parse import urlsplit

from aiohttp import web, WSMsgType

SID = re.compile(r"[A-Za-z0-9_-]{22}")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
DIGEST = re.compile(r"[0-9a-f]{64}")
PROFILES = {f"{r}-{d}" for r in ("auto","native","canvas","gl","raf") for d in ("hw","auto","sw")}
PAIR_TTL = 300
SESSION_TTL = 8 * 3600
MAX_VIDEO = 8 * 1024 * 1024
MAX_CONTROL = 4096
HEADER = {
    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

def origin_url(value, *, test_loopback=False):
    """Only an exact HTTPS origin, never URL credentials/path/query/fragment."""
    try:
        u = urlsplit(value)
        if (u.scheme not in ("https", "http") or not u.hostname or u.username is not None
                or u.password is not None or u.path not in ("","/") or u.query or u.fragment
                or not re.fullmatch(r"[A-Za-z0-9.-]+", u.hostname)
                or (u.scheme != "https" and not (test_loopback and u.hostname == "127.0.0.1"))):
            raise ValueError()
        port = u.port
        if port == 0 and not test_loopback:
            raise ValueError()
        if port is not None and not 1 <= port <= 65535:
            raise ValueError()
        host = u.hostname.lower()
        if port is not None and port != (443 if u.scheme == "https" else 80):
            host += ":"+str(port)
        return u.scheme+"://"+host
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Use an HTTPS relay origin, e.g. https://display.example.org") from None

def validate_secret(value):
    if not isinstance(value,str) or not TOKEN.fullmatch(value):
        raise ValueError("Relay secret must be a randomly generated 43-character token")
    return value

def digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()

def equal(a,b):
    return isinstance(a,str) and a.isascii() and hmac.compare_digest(a,b)

class Bucket:
    def __init__(self,rate,capacity):
        self.rate,self.capacity,self.tokens,self.at=rate,capacity,capacity,time.monotonic()
    def take(self,amount=1):
        now=time.monotonic()
        self.tokens=min(self.capacity,self.tokens+(now-self.at)*self.rate)
        self.at=now
        if self.tokens < amount:
            return False
        self.tokens-=amount
        return True

@dataclass
class Session:
    sid: str
    host: web.WebSocketResponse
    verifier: str
    expires: float
    cookie: str = ""
    paired: bool = False
    used: bool = False
    viewer: web.WebSocketResponse | None = None

JOIN_PAGE = """<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width, initial-scale=1"><title>USB-Display Internet</title><style>body{font:16px system-ui;background:#101722;color:#e8eef5;margin:32px;max-width:560px}h1{font-size:24px}button{font:inherit;background:#2563eb;color:white;border:0;border-radius:8px;padding:12px 18px}</style></head>
<body><h1>USB-Display Internet</h1><p id="status">This private session link allows viewing the virtual Windows display. Touch and audio are controlled by the PC.</p><button id="join">Connect</button><script>
const token = location.hash.slice(1);
history.replaceState(null,"",location.pathname+location.search);
const status = document.getElementById("status");
const button = document.getElementById("join");
const profile = new URLSearchParams(location.search).get("profile") || "auto-hw";
if (!/^[A-Za-z0-9_-]{43}$/.test(token)) {
  button.disabled = true; status.textContent = "Missing private link. Start a new session on the PC.";
}
button.onclick = async () => {
  button.disabled = true; status.textContent = "Connecting…";
  try {
    const response = await fetch(location.pathname,{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify({token,profile})});
    if (!response.ok) throw Error();
    const {path} = await response.json();
    location.replace(path);
  } catch (_) { status.textContent = "Connection unavailable or link expired. Start a new session on the PC."; }
};
</script></body></html>"""

class Relay:
    def __init__(self,origin,secret,*,test_loopback=False,pair_ttl=PAIR_TTL):
        self.origin=origin_url(origin,test_loopback=test_loopback)
        self.host=urlsplit(self.origin).netloc
        self.secret=validate_secret(secret)
        self.pair_ttl=pair_ttl
        self.session=None
        self.registering=False
        self.pair_attempts=Bucket(3,20)
        self.host_attempts=Bucket(2,10)

    def response_headers(self):
        ws=self.origin.replace("https://","wss://").replace("http://","ws://")
        return {**HEADER,"Content-Security-Policy":
            f"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; media-src 'self' blob:; img-src 'self' data:; connect-src 'self' {ws}; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"}

    @web.middleware
    async def host_guard(self,request,handler):
        if request.host != self.host:
            raise web.HTTPForbidden()
        if request.method not in ("GET","HEAD","POST"):
            raise web.HTTPMethodNotAllowed(request.method,["GET","HEAD","POST"])
        return await handler(request)

    def application(self):
        app=web.Application(middlewares=[self.host_guard],client_max_size=1024)
        app.router.add_get("/",self.home)
        app.router.add_get("/host/{sid}",self.host_socket)
        app.router.add_get("/join/{sid}",self.join_page)
        app.router.add_post("/join/{sid}",self.pair)
        app.router.add_get("/view/{sid}/",self.viewer_page)
        app.router.add_get("/view/{sid}/ws",self.viewer_socket)
        app.on_shutdown.append(self.shutdown)
        return app

    async def home(self,request):
        return web.Response(text="USB-Display Internet relay. Start a session on the PC.",headers=HEADER)

    async def join_page(self,request):
        # Do not disclose whether a supplied ID is live until token validation.
        return web.Response(text=JOIN_PAGE,content_type="text/html",headers=self.response_headers())

    def current(self,request):
        s=self.session
        if s is None or s.host.closed or request.match_info["sid"]!=s.sid:
            raise web.HTTPForbidden()
        return s

    async def pair(self,request):
        if request.headers.get("Origin")!=self.origin or not self.pair_attempts.take():
            raise web.HTTPForbidden()
        try:
            data=await request.json()
            token,profile=data["token"],data["profile"]
            if not isinstance(token,str) or not TOKEN.fullmatch(token) or not isinstance(profile,str) or profile not in PROFILES:
                raise ValueError()
        except (ValueError,TypeError,KeyError):
            raise web.HTTPForbidden() from None
        s=self.current(request)
        if s.paired or time.monotonic()>s.expires or not equal(digest(token),s.verifier):
            raise web.HTTPForbidden()
        s.paired=True
        s.verifier=""
        s.cookie=secrets.token_urlsafe(32)
        response=web.json_response({"path":f"/view/{s.sid}/?profile={profile}"},headers=HEADER)
        response.set_cookie("usb_remote",s.cookie,secure=True,httponly=True,samesite="Strict",
                            path=f"/view/{s.sid}/",max_age=SESSION_TTL)
        return response

    def authenticated(self,request):
        s=self.current(request)
        if not s.paired or not s.cookie or not equal(request.cookies.get("usb_remote",""),s.cookie):
            raise web.HTTPForbidden()
        return s

    async def viewer_page(self,request):
        self.authenticated(request)
        return web.Response(text=Path(__file__).with_name("index.html").read_text(encoding="utf-8"),
                            content_type="text/html",headers=self.response_headers())

    async def host_socket(self,request):
        sid=request.match_info["sid"]
        if (not SID.fullmatch(sid) or request.headers.get("Origin") is not None
                or not self.host_attempts.take()
                or not equal(request.headers.get("Authorization",""),"Bearer "+self.secret)):
            raise web.HTTPForbidden()
        if self.session is not None or self.registering:
            raise web.HTTPConflict()
        ws=web.WebSocketResponse(max_msg_size=MAX_VIDEO,compress=False,heartbeat=15)
        if not ws.can_prepare(request).ok:
            raise web.HTTPBadRequest()
        self.registering=True
        s=None
        try:
            await ws.prepare(request)
            msg=await ws.receive(timeout=5)
            if msg.type!=WSMsgType.TEXT or len(msg.data)>256 or not DIGEST.fullmatch(msg.data):
                await ws.close(code=1008)
                return ws
            s=Session(sid,ws,msg.data,time.monotonic()+self.pair_ttl)
            self.session=s
            await ws.send_str("relay:registered")
            traffic=Bucket(7_000_000,MAX_VIDEO*2)
            frames=Bucket(300,500)
            async with asyncio.timeout(SESSION_TTL):
                async for msg in ws:
                    if msg.type not in (WSMsgType.TEXT,WSMsgType.BINARY):
                        break
                    payload=msg.data
                    if not frames.take() or not traffic.take(len(payload)):
                        await ws.close(code=1008,message=b"Rate limit")
                        break
                    if not s.viewer or s.viewer.closed:
                        # No media sent (or retained) before a viewer is authorized.
                        continue
                    async with asyncio.timeout(3):
                        if msg.type==WSMsgType.BINARY:
                            if len(payload)<=9 or payload[0] not in (0,1,2):
                                break
                            await s.viewer.send_bytes(payload)
                        elif payload in ("audio:on","audio:off","input:touch","input:off","shutdown"):
                            await s.viewer.send_str(payload)
                        else:
                            break
        except (asyncio.TimeoutError,ConnectionError,RuntimeError):
            pass
        finally:
            if s is not None and self.session is s:
                self.session=None
                if s.viewer is not None:
                    await s.viewer.close()
            self.registering=False
            if not ws.closed:
                await ws.close()
        return ws

    async def viewer_socket(self,request):
        if request.headers.get("Origin") != self.origin:
            raise web.HTTPForbidden()
        s=self.authenticated(request)
        if s.used or time.monotonic()>s.expires:
            raise web.HTTPForbidden()
        ws=web.WebSocketResponse(max_msg_size=MAX_CONTROL,compress=False,heartbeat=15)
        if not ws.can_prepare(request).ok:
            raise web.HTTPBadRequest()
        s.used=True
        try:
            await ws.prepare(request)
            if self.session is not s or s.host.closed:
                return ws
            s.viewer=ws
            async with asyncio.timeout(3):
                await s.host.send_str("relay:viewer-connected")
            rate=Bucket(300,300)
            async for msg in ws:
                if msg.type!=WSMsgType.TEXT or not rate.take():
                    break
                # Fullscreen is browser-local on the Internet; no ADB action.
                if msg.data=="need_fullscreen":
                    continue
                if not (msg.data=="keyframe" or msg.data.startswith(("stats:","touch:"))):
                    break
                async with asyncio.timeout(3):
                    await s.host.send_str(msg.data)
        except (asyncio.TimeoutError,ConnectionError,RuntimeError):
            pass
        finally:
            # A pairing is single-use. Disconnect closes the PC tunnel and
            # forces a new locally authorized session; no unattended reconnect.
            if not ws.closed:
                await ws.close()
            if not s.host.closed:
                await s.host.close()
        return ws

    async def shutdown(self,app):
        s=self.session
        if s:
            if s.viewer:
                await s.viewer.close()
            await s.host.close()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port",type=int,default=8765,help="Local reverse proxy upstream port")
    p.add_argument("--generate-secret",action="store_true")
    args=p.parse_args()
    if args.generate_secret:
        print(secrets.token_urlsafe(32))
        return
    try:
        relay=Relay(os.environ.get("USB_DISPLAY_RELAY_ORIGIN",""),os.environ.get("USB_DISPLAY_RELAY_SECRET",""))
    except ValueError as exc:
        p.error(str(exc))
    web.run_app(relay.application(),host="127.0.0.1",port=args.port,access_log=None,print=None)

if __name__=="__main__":
    main()
