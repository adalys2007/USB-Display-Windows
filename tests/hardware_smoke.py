"""Opt-in, REAL Windows/Android smoke test. Run elevated with phone connected.
No simulation and no replacement of the primary monitor.
"""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import argparse
import asyncio
import threading
import time

from adb_manager import ADB
from virtual_display import VirtualDisplay, find_adapter
from windows_display import dpi_awareness, monitors, refresh_rate
from streaming_server import StreamServer
from tui import DisplayState


async def verify(args):
    from windows_capture import Capture
    from windows_audio import Audio
    dpi_awareness()
    adb = ADB(args.adb)
    state = DisplayState(port=args.port)
    key = threading.Event()
    server = StreamServer(args.port,key,lambda:None,state)
    display = VirtualDisplay(1280,720,30)
    capture = audio = None
    errors = []
    old_awake = None
    original = None
    try:
        adb.select(args.serial)
        state.device_name, _ = adb.details()
        print("PASS ADB authorized USB selection:", adb.serial, state.device_name)
        old_awake = adb.run("shell","settings","get","global","stay_on_while_plugged_in")
        await server.start()
        adb.pairing_token = server.token
        await asyncio.to_thread(adb.reverse,args.port)
        assert f"tcp:{args.port}" in adb.run("reverse","--list")
        print("PASS USB reverse installed; server bound to",server.runner.addresses)
        await asyncio.to_thread(adb.keep_awake)
        before = monitors()
        target = await asyncio.to_thread(display.start)
        original = display.original
        assert target.is_vdd and not target.primary and target.name not in [m.name for m in before]
        assert target.size == (1280,720) and refresh_rate(target.name)==60
        print("PASS actual independent monitor:",target)
        capture = Capture(target,30,2000,args.encoder,server.publish,key)
        await asyncio.to_thread(capture.start)
        assert capture.latest is not None
        print("PASS WGC frame and H.264 IDR encode probe:",capture.encoder_name)
        audio = Audio(server.publish)
        await asyncio.to_thread(audio.start)
        server.set_audio(True)
        await asyncio.to_thread(adb.open)
        print("On Android, tap Fullscreen. Keep Wi-Fi OFF. Drag a Notepad window onto the virtual display.")
        print("Play a Windows system sound or ordinary playback; verify it is audible on the phone.")
        end = time.monotonic()+args.seconds
        while time.monotonic()<end:
            if capture.error: raise capture.error
            if audio.error: raise audio.error
            await asyncio.sleep(.25)
            server.telemetry()
            if state.frames_sent >= 60 and server.audio_packets_sent >= 50:
                break
        assert state.frames_sent >= 60, "Android WebSocket did not receive at least 60 H.264 frames"
        assert server.audio_packets_sent >= 50, "Android WebSocket did not receive at least 50 Opus packets"
        print("PASS WebSocket delivery to browser:",state.frames_sent,"video frames,",server.audio_packets_sent,"audio packets")
        key.set()
        answer = await asyncio.to_thread(input,"Did Android show ONLY the separate virtual desktop, and play Windows audio? [y/N] ")
        if answer.lower() != "y":
            raise RuntimeError("Physical viewing/listening check not confirmed")
        print("PASS manual Android playback and non-mirroring verification")
    except BaseException as exc:
        errors.append(str(exc) or type(exc).__name__)
    finally:
        async def cleanup(name,fn):
            try:
                if await asyncio.to_thread(fn) is False:
                    errors.append(name+" cleanup failed")
            except Exception as exc:
                errors.append(name+": "+str(exc))
        if audio: await cleanup("audio",audio.close)
        if capture: await cleanup("video",capture.close)
        try: await server.stop()
        except Exception as exc: errors.append(str(exc))
        await cleanup("ADB",adb.close)
        await cleanup("display",display.close)
        try:
            if display.instance:
                assert find_adapter()["problem"]==22
                assert not any(m.is_vdd for m in monitors())
                assert not display.backup.exists()
                assert (display.path.read_bytes() if display.path.exists() else None)==display.original
                print("PASS monitor removal and VDD XML restoration")
            if old_awake is not None:
                assert adb.run("shell","settings","get","global","stay_on_while_plugged_in")==old_awake
                assert f"tcp:{args.port}" not in adb.run("reverse","--list")
                print("PASS Android stay-awake and reverse restoration")
        except Exception as exc:
            errors.append("cleanup verification: "+str(exc))
    if errors:
        print("FAIL:", "; ".join(errors),file=sys.stderr)
        return 1
    print("All physical smoke checks passed.")
    return 0


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--serial")
    p.add_argument("--adb")
    p.add_argument("--port",type=int,default=8443)
    p.add_argument("--seconds",type=int,default=60)
    p.add_argument("--encoder",choices=["auto","nvenc","qsv","amf","x264"],default="auto")
    args=p.parse_args()
    if sys.platform!="win32":
        p.error("Real hardware smoke test requires Windows 11 x64.")
    sys.exit(asyncio.run(verify(args)))
