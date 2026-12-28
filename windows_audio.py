"""WASAPI playback-loopback only; never select a microphone endpoint."""
import ctypes
import sys
import threading
import numpy as np
from encoder import OpusEncoder


def playback_loopback(sc):
    speaker = sc.default_speaker()
    if speaker is None:
        raise RuntimeError("No default Windows playback endpoint")
    endpoint = sc.get_microphone(id=speaker.id, include_loopback=True)
    if not getattr(endpoint, "isloopback", False) or endpoint.id != speaker.id:
        raise RuntimeError("Refusing capture: endpoint is not the default render loopback")
    return endpoint


class Audio:
    def __init__(self,publish,log=print):
        self.publish,self.log = publish,log
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.worker = None
        self.error = None

    def start(self):
        if self.worker and self.worker.is_alive():
            if self.stop_event.is_set():
                raise RuntimeError("Previous WASAPI capture has not closed yet")
            return
        self.stop_event.clear()
        self.ready.clear()
        self.error = None
        self.worker = threading.Thread(target=self._record, name="wasapi-loopback",daemon=True)
        self.worker.start()
        if not self.ready.wait(8) or self.error:
            self.close()
            raise RuntimeError(f"WASAPI loopback failed: {self.error or 'timeout'}")

    def _record(self):
        initialized = False
        try:
            # SoundCard 0.4.6 initializes COM when mediafoundation is first
            # imported. Do NOT initialize twice before that import: its
            # HRESULT checker rejects S_FALSE. Transfer its first COM init
            # to this thread's finally block; explicitly initialize each
            # subsequent worker, because COM initialization is thread-local.
            fresh = "soundcard.mediafoundation" not in sys.modules
            import soundcard as sc
            if fresh:
                from soundcard import mediafoundation
                initialized = bool(mediafoundation._com.com_loaded)
                mediafoundation._com.com_loaded = False
                if not initialized:
                    raise RuntimeError("SoundCard did not initialize COM on capture thread")
            else:
                hr = ctypes.windll.ole32.CoInitializeEx(None, 0)
                if hr not in (0, 1):
                    raise RuntimeError(f"CoInitializeEx failed: {hr:#x}")
                initialized = True
            endpoint = playback_loopback(sc)
            encoder = OpusEncoder()
            with endpoint.recorder(samplerate=48000, channels=[0,1], blocksize=960) as recorder:
                self.ready.set()
                while not self.stop_event.is_set():
                    samples = recorder.record(numframes=960)
                    samples = np.nan_to_num(samples, nan=0.0, posinf=1., neginf=-1.)
                    for kind,ts,payload in encoder.encode(samples):
                        if not self.stop_event.is_set():
                            self.publish(kind,ts,payload)
        except Exception as exc:
            self.error = exc
            self.ready.set()
        finally:
            if initialized:
                ctypes.windll.ole32.CoUninitialize()

    def close(self):
        self.stop_event.set()
        if self.worker:
            self.worker.join(timeout=5)
            if self.worker.is_alive():
                self.log("Audio endpoint still closing; no further audio packets will be sent.")
                return False
            else:
                self.worker = None

        return True
