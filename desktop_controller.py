"""Thread-safe bridge from a native desktop UI to the existing session engine."""
from dataclasses import dataclass, field, replace
from collections import deque
import asyncio
import argparse
import json
import os
from pathlib import Path
import queue
import threading


@dataclass(frozen=True)
class DesktopOptions:
    resolution: str = "1280x720"
    fps: int = 90
    bitrate: int = 4500
    encoder: str = "auto"
    serial: str = ""
    audio: bool = False
    touch: bool = False
    phone_renderer: str = "auto"
    phone_decoder: str = "hw"
    port: int = 8443
    adb: str = ""
    internet_relay: str = ""
    relay_secret: str = field(default="",repr=False)

    def arguments(self):
        from main import arguments, parse_resolution
        # Validate before launching anything. The CLI is the source of truth.
        try:
            parse_resolution(self.resolution)
            if not 1 <= self.fps <= 120 or not 100 <= self.bitrate <= 50000 or not 1 <= self.port <= 65535:
                raise ValueError("FPS: 1–120; bitrate: 100–50000 kbps; port: 1–65535")
            if self.encoder not in ("auto","nvenc","qsv","amf","x264"):
                raise ValueError("Unknown encoder")
            if self.phone_renderer not in ("auto","native","canvas","gl","raf") or self.phone_decoder not in ("hw","auto","sw"):
                raise ValueError("Unknown Android playback mode")
            argv = ["--resolution", self.resolution, "--fps", str(self.fps),
                    "--bitrate", str(self.bitrate), "--encoder", self.encoder,
                    "--phone-renderer", self.phone_renderer, "--phone-decoder", self.phone_decoder,
                    "--port", str(self.port), "--no-tui"]
            if self.internet_relay:
                from internet_relay import validate_secret
                validate_secret(self.relay_secret)
                argv += ["--internet-relay",self.internet_relay]
            else:
                if self.serial:
                    argv += ["--serial",self.serial]
                if self.adb:
                    argv += ["--adb",self.adb]
            if self.audio:
                argv.append("--audio")
            if self.touch:
                argv.append("--touch")
            args=arguments(argv)
            if self.internet_relay:
                args.relay_secret=self.relay_secret
            return args
        except (SystemExit,argparse.ArgumentTypeError) as exc:
            raise ValueError(str(exc) if isinstance(exc,argparse.ArgumentTypeError) else "Invalid session settings") from exc


def settings_path():
    return Path(os.environ.get("LOCALAPPDATA",Path.home()/".config"))/"USB-Display"/"settings.json"


def load_options(path=None):
    path=path or settings_path()
    try:
        data=json.loads(path.read_text(encoding="utf-8"))
        allowed=DesktopOptions.__dataclass_fields__
        if not isinstance(data,dict):
            return DesktopOptions()
        defaults=DesktopOptions()
        fields={k:v for k,v in data.items() if k in allowed and type(v)==type(getattr(defaults,k))}
        # Never use a relay or private credential saved by an older build.
        fields.pop("internet_relay",None)
        fields.pop("relay_secret",None)
        options=DesktopOptions(**fields)
        options.arguments()
        # Do not silently re-enable remote input across application restarts.
        return replace(options,serial="",touch=False,audio=False,adb="",internet_relay="",relay_secret="")
    except (OSError,ValueError,TypeError,AttributeError):
        return DesktopOptions()


def save_options(options,path=None):
    from dataclasses import asdict
    path=path or settings_path()
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(asdict(replace(options,serial="",touch=False,audio=False,adb="",internet_relay="",relay_secret="")),indent=2),encoding="utf-8")
    os.replace(temp,path)


class SessionBridge:
    """Only immutable snapshots and bounded logs cross the Tk/asyncio boundary."""
    def __init__(self):
        self._lock=threading.Lock()
        self.stop_requested=threading.Event()
        self._loop=self._stop=self._enqueue=self._key=None
        self._state=None
        self._phase="starting"
        self.logs=queue.Queue(maxsize=256)
        self.result=None

    def log(self,message):
        message=str(message)
        try:
            self.logs.put_nowait(message)
        except queue.Full:
            try:
                self.logs.get_nowait()
            except queue.Empty:
                pass
            try:
                self.logs.put_nowait(message)
            except queue.Full:
                pass

    def bind(self,loop,stop,enqueue,key):
        with self._lock:
            self._loop,self._stop,self._enqueue,self._key=loop,stop,enqueue,key
            # bind() is called by the owning asyncio thread, so a stop
            # requested before startup must be observed immediately.
            if self.stop_requested.is_set():
                stop.set()

    def detach(self):
        with self._lock:
            self._loop=self._stop=self._enqueue=self._key=None

    def publish(self,state,phase=None):
        with self._lock:
            self._state=replace(state,events=deque(state.events,maxlen=8))
            if phase is not None:
                self._phase="stopping" if self.stop_requested.is_set() else phase

    def snapshot(self):
        with self._lock:
            return self._phase,self._state,self.result

    def stop(self):
        self.stop_requested.set()
        with self._lock:
            if self._phase not in ("finished","error"):
                self._phase="stopping"
            if self._loop and self._stop:
                try:
                    self._loop.call_soon_threadsafe(self._stop.set)
                except RuntimeError:
                    pass

    def action(self,name):
        if name not in ("open","audio","keyframe","approve"):
            return False
        with self._lock:
            if self.stop_requested.is_set() or self._phase!="running" or not self._loop:
                return False
            try:
                if name=="keyframe":
                    self._key.set()
                else:
                    self._enqueue(name)
                return True
            except RuntimeError:
                return False

    def finish(self,result):
        with self._lock:
            self.result=int(result)
            self._phase="finished" if result==0 else "error"


class DesktopSession:
    def __init__(self,options,engine=None):
        self.args=options.arguments()
        self.bridge=SessionBridge()
        self.engine=engine
        self.thread=threading.Thread(target=self._run,name="usb-display-session",daemon=False)

    def start(self):
        self.thread.start()
        return self

    def _run(self):
        result=1
        try:
            if self.engine is None:
                from main import session
                engine=session
            else:
                engine=self.engine
            result=asyncio.run(engine(self.args,self.bridge))
        except Exception as exc:
            self.bridge.log(f"ERROR: {exc}")
        finally:
            self.bridge.detach()
            self.bridge.finish(result)

    def stop(self):
        self.bridge.stop()

    def running(self):
        return self.thread.is_alive()
