"""Low-delay H.264 Annex-B access units and raw Opus packets via PyAV."""
from fractions import Fraction
import re
import time

import av
import numpy as np

START = b"\x00\x00\x00\x01"
NAL_START = re.compile(b"\x00\x00(?:\x00)?\x01")
CODECS = {
    "nvenc": ("h264_nvenc", {"preset":"p1","tune":"ull","zerolatency":"1","forced-idr":"1","profile":"baseline","rc":"cbr","delay":"0","rc-lookahead":"0"}),
    "qsv": ("h264_qsv", {"preset":"veryfast","look_ahead":"0","forced_idr":"1","profile":"baseline","async_depth":"1"}),
    "amf": ("h264_amf", {"usage":"ultralowlatency","quality":"speed","profile":"baseline","header_insertion_mode":"idr"}),
    "x264": ("libx264", {"preset":"ultrafast","tune":"zerolatency","profile":"baseline",
                         "x264-params":"annexb=1:repeat-headers=1:scenecut=0"}),
}


def nals(data):
    starts = list(NAL_START.finditer(data))
    if not starts:
        # Some hardware encoders return length-prefixed NAL units.
        units = []
        i = 0
        while i + 4 <= len(data):
            count = int.from_bytes(data[i:i+4],"big")
            i += 4
            if count <= 0 or i + count > len(data):
                raise RuntimeError("Unsupported H.264 bitstream format")
            units.append(data[i:i+count])
            i += count
        if i != len(data) or not units:
            raise RuntimeError("Malformed H.264 access unit")
        return units
    return [data[m.end():starts[i+1].start() if i+1<len(starts) else len(data)]
            for i,m in enumerate(starts) if m.end() < (starts[i+1].start() if i+1<len(starts) else len(data))]


def extra_nals(data):
    # AVCDecoderConfigurationRecord, or Annex-B extradata.
    if not data:
        return []
    if data[0] != 1:
        return nals(data)
    if len(data)<7:
        return []
    i = 6
    out = []
    count = data[5] & 31
    for _ in range(2):
        for unused in range(count):
            if i+2>len(data): return out
            size = int.from_bytes(data[i:i+2],"big")
            i += 2
            if i+size>len(data): return out
            out.append(data[i:i+size])
            i += size
        if i>=len(data): break
        count = data[i]
        i += 1
    return out


class H264Encoder:
    def __init__(self, width, height, fps, bitrate, preference="auto", log=print):
        self.width,self.height,self.fps = width,height,fps
        self.bitrate = bitrate
        self.parameter_sets = {}
        self.counter = 0
        self.origin = time.monotonic_ns()//1000
        self.ctx = None
        self.name = ""
        choices = list(CODECS) if preference == "auto" else [preference]
        candidates = []
        for key in choices:
            # NVENC accepts BGRA desktop frames and can convert to 4:2:0 itself.
            # Keep the known CPU-converted path if the GPU/driver rejects BGRA.
            candidates.extend((key, fmt) for fmt in (
                ("bgra", "nv12", "yuv420p") if key == "nvenc" else
                ("nv12",) if key in ("qsv", "amf") else ("yuv420p",)))
        failures = []
        for key, pixel_format in candidates:
            try:
                self._open(key, pixel_format)
                # Real encoding probe, not just advertised codec enumeration.
                blank = np.zeros((height,width,4), dtype=np.uint8)
                packets = self.encode(blank, force=True)
                for _ in range(5):
                    if any(t == 1 for t,_,_ in packets): break
                    packets += self.encode(blank, force=True)
                if not any(t == 1 for t,_,_ in packets):
                    raise RuntimeError("Encoder did not return an IDR with SPS/PPS")
                # Fresh encoder for the actual session: no probe frames on the wire.
                self.ctx = None
                self._open(key, pixel_format)
                self.name = CODECS[key][0]
                self.input_format = pixel_format
                log(f"Encoder ready: {self.name} ({pixel_format} input)")
                break
            except Exception as exc:
                self.ctx = None
                failures.append(f"{key}/{pixel_format}: {exc}")
                log(f"Encoder {key}/{pixel_format} unavailable: {exc}")
        if self.ctx is None:
            raise RuntimeError("No working H.264 encoder: " + "; ".join(failures))

    def _open(self,key,pixel_format):
        codec,options = CODECS[key]
        ctx = av.CodecContext.create(codec,"w")
        ctx.width,ctx.height = self.width,self.height
        ctx.pix_fmt = pixel_format
        ctx.time_base = Fraction(1,self.fps)
        ctx.framerate = Fraction(self.fps,1)
        ctx.bit_rate = self.bitrate*1000
        ctx.gop_size = max(1, self.fps*2)
        ctx.max_b_frames = 0
        opts = options.copy()
        if key == "nvenc" and pixel_format == "bgra":
            opts["rgb_mode"] = "yuv420"
        ctx.options = opts
        ctx.open()
        self.ctx = ctx
        self.counter = 0
        self.parameter_sets = {}
        self.origin = time.monotonic_ns()//1000

    def encode(self, bgra, force=False):
        # The capture producer replaces the ndarray instead of mutating it.
        # PyAV owns a reference to this contiguous buffer; avoid a second
        # CPU-side full-frame copy when wrapping it.
        array = np.ascontiguousarray(bgra)
        frame = av.VideoFrame.from_numpy_buffer(array, format="bgra")
        if self.ctx.pix_fmt != "bgra" or (frame.width, frame.height) != (self.width, self.height):
            frame = frame.reformat(width=self.width,height=self.height,format=self.ctx.pix_fmt)
        frame.pts = self.counter
        frame.time_base = self.ctx.time_base
        self.counter += 1
        if force:
            frame.pict_type = av.video.frame.PictureType.I
        results = []
        for packet in self.ctx.encode(frame):
            units = nals(bytes(packet))
            extra = extra_nals(self.ctx.extradata) if not all(t in self.parameter_sets for t in (7,8)) else []
            for unit in extra + units:
                if unit and unit[0]&31 in (7,8):
                    self.parameter_sets[unit[0]&31] = unit
            is_idr = any(unit[0]&31 == 5 for unit in units)
            if is_idr:
                if not all(t in self.parameter_sets for t in (7,8)):
                    raise RuntimeError("IDR missing H.264 parameter sets")
                units = [self.parameter_sets[7], self.parameter_sets[8]] + [u for u in units if u[0]&31 not in (7,8)]
            stamp = self.origin + int(Fraction(packet.pts if packet.pts is not None else frame.pts, self.fps)*1_000_000)
            results.append((1 if is_idr else 0, stamp, b"".join(START+u for u in units)))
        return results

    def close(self):
        self.ctx = None


class OpusEncoder:
    def __init__(self):
        self.ctx = av.CodecContext.create("libopus","w")
        self.ctx.sample_rate = 48000
        self.ctx.layout = "stereo"
        self.ctx.format = "flt"
        self.ctx.bit_rate = 128000
        self.ctx.time_base = Fraction(1,48000)
        self.ctx.options = {"frame_duration":"20","application":"lowdelay"}
        self.ctx.open()
        self.counter = 0
        self.origin = time.monotonic_ns()//1000

    def encode(self,samples):
        samples = np.asarray(samples,dtype=np.float32)
        if samples.shape != (960,2):
            raise ValueError("Opus requires 960 stereo samples (20 ms at 48kHz)")
        samples = np.ascontiguousarray(samples.reshape(1,-1))
        frame = av.AudioFrame.from_ndarray(samples,format="flt",layout="stereo")
        frame.sample_rate = 48000
        frame.pts = self.counter
        frame.time_base = Fraction(1,48000)
        self.counter += 960
        return [(2, max(0,self.origin + int((p.pts if p.pts is not None else frame.pts)*1_000_000/48000)), bytes(p))
                for p in self.ctx.encode(frame)]
