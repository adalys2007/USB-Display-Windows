"""WGC capture of exactly the verified MttVDD monitor. Latest-frame buffering."""
import importlib.metadata
import importlib.util
import sys
from pathlib import Path
import threading
import time
from windows_display import monitors
from encoder import H264Encoder


def load_wgc():
    """Load the pinned wheel under a private package name: this file intentionally
    has the project-requested name windows_capture.py, which shadows the wheel."""
    alias = "_usbdisplay_wgc"
    if alias in sys.modules:
        return sys.modules[alias]
    if getattr(sys,"frozen",False):
        location = Path(sys._MEIPASS)/"vendor"/"wgc"/"__init__.py"
    else:
        dist = importlib.metadata.distribution("windows-capture")
        location = dist.locate_file("windows_capture/__init__.py")
    if not location.is_file():
        raise RuntimeError("Windows Graphics Capture wheel files are missing")
    spec = importlib.util.spec_from_file_location(alias, location,
        submodule_search_locations=[str(location.parent)])
    if spec is None or spec.loader is None:
        raise RuntimeError("windows-capture wheel not found")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(alias, None)
        raise
    return mod


def wait_until(deadline, stop_event):
    """Pace via time.sleep (Python 3.11+ Windows high-resolution timer).
    Check stop at most every 50 ms; avoid coarse Event.wait on Windows."""
    while not stop_event.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(remaining, .05))


class Capture:
    def __init__(self, target, fps, bitrate, preference, publish, keyframe, log=print):
        self.target = target
        self.fps = fps
        self.bitrate = bitrate
        self.preference = preference
        self.publish = publish
        self.keyframe = keyframe
        self.log = log
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.lock = threading.Lock()
        self.latest = None
        self.control = None
        self.worker = None
        self.error = None
        self.encoder = None
        self.encoder_name = ""
        self.input_format = ""
        self.stats_lock = threading.Lock()
        self.stat_time = time.monotonic()
        self.captured_count = self.encoded_count = self.encode_calls = 0
        self.encode_seconds = 0.0
        self.latest_at = 0.0

    def verify_target(self):
        current = monitors()
        found = [m for m in current if m.name == self.target.name and m.is_vdd and not m.primary]
        if len(found)!=1 or found[0].size != self.target.size or found[0].rect != self.target.rect:
            raise RuntimeError("Virtual display topology/mode changed; stopping rather than capturing another display.")
        return found[0]

    def start(self):
        WindowsCapture = load_wgc().WindowsCapture
        current = self.verify_target()
        cap = WindowsCapture(monitor_index=current.index, cursor_capture=True)
        self.capture = cap
        @cap.event
        def on_frame_arrived(frame, capture_control):
            if self.stop_event.is_set():
                capture_control.stop()
                return
            if (frame.width, frame.height) != self.target.size:
                self.error = RuntimeError("WGC frame size changed")
                self.stop_event.set()
                capture_control.stop()
                return
            # Copy while the native frame is valid, but outside the latest
            # frame lock so the encoder is never blocked on the full copy.
            image = frame.frame_buffer.copy()
            with self.lock:
                self.latest = image
                self.latest_at = time.monotonic()
            with self.stats_lock:
                self.captured_count += 1
            self.ready.set()

        @cap.event
        def on_closed():
            if not self.stop_event.is_set():
                self.error = RuntimeError("WGC session closed")
                self.stop_event.set()
            self.ready.set()

        try:
            self.control = cap.start_free_threaded()
            if not self.ready.wait(12) or self.latest is None:
                raise RuntimeError("Windows Graphics Capture produced no virtual-monitor frames.")
            after = self.verify_target()
            if after.index != current.index:
                raise RuntimeError("Display enumeration changed while starting WGC")
            w,h = self.target.size
            self.encoder = H264Encoder(w,h,self.fps,self.bitrate,self.preference,self.log)
            self.encoder_name = self.encoder.name
            self.input_format = self.encoder.input_format
            with self.stats_lock:
                self.stat_time = time.monotonic()
                self.captured_count = self.encoded_count = self.encode_calls = 0
                self.encode_seconds = 0.0
            self.keyframe.set()
            self.worker = threading.Thread(target=self._encode, name="video-encoder", daemon=True)
            self.worker.start()
        except BaseException:
            self.close()
            raise

    def _encode(self):
        period = 1/self.fps
        deadline = time.monotonic()
        check_at = deadline + 1
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                if now >= check_at:
                    self.verify_target()
                    check_at = now+1
                with self.lock:
                    frame = self.latest
                force = self.keyframe.is_set()
                if force:
                    self.keyframe.clear()
                encode_start = time.monotonic()
                try:
                    packets = self.encoder.encode(frame, force)
                except Exception:
                    if self.preference != "auto" or self.encoder.name == "libx264":
                        raise
                    self.log("Hardware encoder failed during streaming; switching to x264")
                    self.encoder.close()
                    self.encoder = H264Encoder(*self.target.size,self.fps,self.bitrate,"x264",self.log)
                    self.encoder_name = self.encoder.name
                    self.input_format = self.encoder.input_format
                    packets = self.encoder.encode(frame,True)
                with self.stats_lock:
                    self.encode_calls += 1
                    self.encoded_count += sum(kind in (0,1) for kind,_,_ in packets)
                    self.encode_seconds += time.monotonic() - encode_start
                for kind,ts,payload in packets:
                    self.publish(kind,ts,payload)
                deadline += period
                now = time.monotonic()
                # If a frame runs late, resume immediately; never stack
                # waits or artificially halve the FPS by skipping a slot.
                if deadline < now:
                    deadline = now
                wait_until(deadline, self.stop_event)
        except Exception as exc:
            self.error = exc
            self.stop_event.set()

    def telemetry(self):
        """Interval measurements; WGC may emit fewer frames for static content."""
        now = time.monotonic()
        with self.stats_lock:
            elapsed = now - self.stat_time
            if elapsed < 1.0:
                return None
            sample = (self.captured_count/elapsed,
                      self.encoded_count/elapsed,
                      self.encode_seconds*1000/max(1,self.encode_calls))
            self.stat_time = now
            self.captured_count = self.encoded_count = self.encode_calls = 0
            self.encode_seconds = 0.0
        return sample

    def close(self):
        self.stop_event.set()
        ok = True
        if self.worker:
            self.worker.join(timeout=8)
            if self.worker.is_alive():
                self.log("Video encoder thread did not stop promptly")
                ok = False
            else:
                self.worker = None
        if self.control:
            try:
                if not self.control.is_finished():
                    self.control.stop()
                self.control.wait()
            except Exception as exc:
                self.log(f"WGC stop: {exc}")
                ok = False
            self.control = None
        if self.encoder and not self.worker:
            self.encoder.close()
            self.encoder = None

        return ok
