"""USB-Display Windows 11 entry point; one session, deterministic cleanup."""
import argparse
import asyncio
import re
import signal
import struct
import sys
import threading
import time

from adb_manager import ADB
from streaming_server import StreamServer
from tui import DisplayState, TerminalUI
from windows_display import dpi_awareness
from virtual_display import VirtualDisplay


def parse_resolution(value):
    if value.lower()=="auto":
        return None
    m = re.fullmatch(r"(\d+)x(\d+)",value.lower())
    if not m:
        raise argparse.ArgumentTypeError("Use WxH or auto")
    w,h = map(int,m.groups())
    if not (320<=w<=7680 and 240<=h<=4320 and w%2==h%2==0):
        raise argparse.ArgumentTypeError("Use even dimensions, width 320..7680 and height 240..4320")
    return w,h


def arguments(argv=None):
    p = argparse.ArgumentParser(description="Real Windows extended monitor over Android USB/ADB")
    p.add_argument("--resolution",type=parse_resolution,default="auto")
    p.add_argument("--fps",type=int,default=30,choices=range(1,121), metavar="1..120")
    p.add_argument("--bitrate",type=int,default=4000,metavar="KBPS")
    p.add_argument("--port",type=int,default=8443)
    p.add_argument("--encoder",choices=["auto","nvenc","qsv","amf","x264"],default="auto")
    p.add_argument("--serial")
    p.add_argument("--internet-relay", metavar="HTTPS_ORIGIN",
                   help="Opt-in Internet mode via a trusted HTTPS relay; no ADB or inbound PC listener")
    p.add_argument("--audio",action="store_true")
    p.add_argument("--touch",action="store_true",help="Enable native Windows touch on the virtual monitor only")
    p.add_argument("--no-open",action="store_true")
    p.add_argument("--phone-renderer",choices=["auto","native","canvas","gl","raf"],default="auto",
                   help="Android renderer; auto tries native video, then Canvas 2D")
    p.add_argument("--phone-decoder",choices=["hw","auto","sw"],default="hw",
                   help="Android WebCodecs hardware acceleration preference")
    p.add_argument("--no-tui",action="store_true")
    p.add_argument("--adb",help="Path to adb.exe")
    args = p.parse_args(argv)
    if not 1<=args.port<=65535 or not 100<=args.bitrate<=50000:
        p.error("port must be 1..65535 and bitrate 100..50000 kbps")
    if args.serial and not re.fullmatch(r"[A-Za-z0-9._:-]+",args.serial):
        p.error("Unsupported serial characters")
    if args.internet_relay:
        from internet_relay import origin_url
        try:
            args.internet_relay = origin_url(args.internet_relay)
        except ValueError as exc:
            p.error(str(exc))
        if args.serial or args.adb:
            p.error("--serial and --adb are USB-only")
        args.no_tui = True
    return args


class SessionStopped(Exception):
    pass


async def session(args, control=None):
    from windows_capture import Capture
    from windows_audio import Audio
    from windows_input import TouchController
    dpi_awareness()
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    key = threading.Event()
    actions = asyncio.Queue(maxsize=8)
    state = DisplayState(port=args.port,fps_target=args.fps,bitrate_kbps=args.bitrate)
    tui = None
    adb = display = capture = audio = server = touch = None
    errors = []
    def log(message):
        if control is not None:
            control.log(str(message))
        elif tui:
            tui.log_event(str(message))
        else:
            print(message,flush=True)
    def enqueue(action):
        def put():
            if not actions.full():
                actions.put_nowait(action)
        loop.call_soon_threadsafe(put)
    def quit_session(*_):
        loop.call_soon_threadsafe(stop.set)
    old_signals = {}
    def publish(phase=None):
        if control is not None:
            control.publish(state,phase)
    if control is None:
        for sig in (signal.SIGINT, signal.SIGTERM):
            old_signals[sig] = signal.signal(sig,quit_session)
    else:
        control.bind(loop,stop,enqueue,key)
        publish("starting")
    try:
        if stop.is_set(): raise SessionStopped()
        internet = bool(args.internet_relay)
        if internet:
            from internet_host import InternetStreamServer
            import os
            secret = getattr(args,"relay_secret",None) or os.environ.get("USB_DISPLAY_RELAY_SECRET","")
            server = InternetStreamServer(args.internet_relay,secret,key,state,log)
            state.device_name = "Internet browser"
            state.transport_mode = "Internet"
            width,height = args.resolution or (1280,720)
        else:
            adb = ADB(args.adb)
            await asyncio.to_thread(adb.select,args.serial)
            state.device_name, detected = await asyncio.to_thread(adb.details)
            width,height = args.resolution or detected
        state.resolution = f"{width}x{height}"
        publish()
        if stop.is_set(): raise SessionStopped()
        if control is None and not args.no_tui and not args.no_open and sys.stdin and sys.stdout and sys.stdin.isatty() and sys.stdout.isatty():
            tui = TerminalUI(state,lambda:enqueue("open"),key.set,lambda:enqueue("audio"),quit_session)
            tui.start()
        if internet:
            log("Internet mode: connecting to the trusted HTTPS relay (no USB/ADB)")
            await server.start()
            state.pairing_url = server.display_url(args.phone_renderer,args.phone_decoder)
            state.relay_connected = True
        else:
            log(f"USB device: {state.device_name}")
            server = StreamServer(args.port,key,lambda:enqueue("fullscreen"),state,log)
            await server.start()
            adb.pairing_token = server.token
            await asyncio.to_thread(adb.reverse,args.port)
            state.pairing_url = adb.display_url(args.phone_renderer,args.phone_decoder)
            state.adb_tunnel = True
            state.stay_awake = await asyncio.to_thread(adb.keep_awake, log)
        publish()
        if stop.is_set(): raise SessionStopped()
        display = VirtualDisplay(width,height,args.fps,log)
        target = await asyncio.to_thread(display.start)
        state.monitor_name = target.name
        state.monitor_active = True
        publish()
        if stop.is_set(): raise SessionStopped()
        if args.touch:
            touch = TouchController(target,log)
            try:
                await asyncio.to_thread(touch.start)
                server.set_touch(touch)
                log("Touch ON — virtual monitor only. Use Fullscreen button on Android.")
            except Exception as exc:
                log(f"Touch unavailable; view-only mode: {exc}")
                await asyncio.to_thread(touch.close)
                touch = None
        capture = Capture(target,args.fps,args.bitrate,args.encoder,server.publish,key,log)
        await asyncio.to_thread(capture.start)
        state.encoder_label = capture.encoder_name
        state.input_format = capture.input_format
        audio = Audio(server.publish,log)
        async def toggle():
            if state.audio_enabled:
                server.set_audio(False)
                state.audio_enabled = False
                await asyncio.to_thread(audio.close)
                log("Audio OFF")
            else:
                try:
                    await asyncio.to_thread(audio.start)
                    state.audio_enabled = True
                    server.set_audio(True)
                    log("Audio ON — default Windows playback loopback")
                except Exception as exc:
                    log(str(exc))
        publish()
        if stop.is_set(): raise SessionStopped()
        if args.audio:
            await toggle()
        if adb and not args.no_open and not stop.is_set():
            try:
                await asyncio.to_thread(adb.open,args.phone_renderer,args.phone_decoder)
            except Exception as exc:
                log(f"Open Chrome manually: {exc}")
        if internet:
            log("Relay ready. Open the private link on your trusted device within 5 minutes. Ctrl+C to stop.")
        else:
            log("Ready: open the paired Android browser. Press O to reopen; Q/Ctrl+C to stop.")
        if (internet or args.no_open) and control is None:
            print("Private session URL (only share with your trusted viewer): "+state.pairing_url,flush=True)
        publish("running" if not stop.is_set() else "stopping")
        next_adb_check = time.monotonic() + 3
        approval_prompt = False
        while not stop.is_set():
            if internet and state.remote_pending and control is None:
                import msvcrt
                if not approval_prompt:
                    # Do not accept keystrokes entered before the pairing prompt.
                    while msvcrt.kbhit():
                        msvcrt.getwch()
                    print("Viewer is waiting. Press Y to authorize or N to deny (30s).",flush=True)
                    approval_prompt = True
                if msvcrt.kbhit():
                    choice=msvcrt.getwch().lower()
                    if choice=="y":
                        server.approve()
                    elif choice=="n":
                        stop.set()
                        continue
            if internet and server.finished:
                if server.error:
                    raise RuntimeError(server.error)
                log("Internet viewer disconnected; removing virtual display.")
                break
            if adb and time.monotonic() >= next_adb_check:
                if await asyncio.to_thread(adb.run,"get-state") != "device":
                    raise RuntimeError("USB device disconnected; reconnect before starting a new session")
                next_adb_check = time.monotonic()+3
            if capture.error:
                raise capture.error
            if state.touch_enabled and touch and touch.error:
                server.set_touch(None)
                log(f"Touch OFF: {touch.error}")
            if state.audio_enabled and audio.error:
                log(f"Audio failed: {audio.error}")
                state.audio_enabled = False
                server.set_audio(False)
                await asyncio.to_thread(audio.close)
            state.encoder_label = capture.encoder_name
            state.input_format = capture.input_format
            server.telemetry()
            metrics = capture.telemetry()
            if metrics:
                state.capture_fps, state.encode_fps, state.encode_ms = metrics
                if args.no_tui and control is None:
                    q, send_ms, peak_ms, drops, requests = state.transport_stats
                    phone = "browser=waiting"
                    if state.browser_stats:
                        rx, dec, drawn, pending, skipped, mode, *renderer = state.browser_stats
                        phone = (f"phone_rx={rx:.1f} decoded={dec:.1f} drawn={drawn:.1f} "
                                 f"decode_q={pending:.0f} draw_skips={skipped:.0f} pref={mode} renderer={renderer[0] if renderer else 'v2'}")
                    log(f"FPS target={state.fps_target} WGC={state.capture_fps:.1f} "
                        f"encoded={state.encode_fps:.1f} sent={state.live_fps:.1f} "
                        f"encode={state.encode_ms:.1f}ms "
                        f"ws_q={q} send={send_ms:.2f}/{peak_ms:.1f}ms "
                        f"dropped_total={drops} key_requests_total={requests} {phone}")
            publish()
            try:
                action = await asyncio.wait_for(actions.get(),.25)
            except asyncio.TimeoutError:
                continue
            try:
                if action == "approve" and internet:
                    server.approve()
                elif action == "audio":
                    await toggle()
                elif action == "open" and adb:
                    await asyncio.to_thread(adb.open,args.phone_renderer,args.phone_decoder)
                elif action == "fullscreen" and adb and not args.no_open and not state.touch_enabled:
                    await asyncio.to_thread(adb.fullscreen)
            except Exception as exc:
                log(f"{action}: {exc}")
    except SessionStopped:
        pass
    except Exception as exc:
        errors.append(str(exc))
        log(f"ERROR: {exc}")
    finally:
        publish("stopping")
        # Independent cleanup: video before removing the virtual output; shutdown text before ADB removal.
        async def cleanup(name,fn):
            try:
                result = await asyncio.to_thread(fn)
                if result is False:
                    errors.append(name+" cleanup failed")
            except Exception as exc:
                errors.append(f"{name}: {exc}")
        if touch:
            if server: server.set_touch(None)
            await cleanup("Touch",touch.close)
        if audio:
            if server: server.set_audio(False)
            await cleanup("Audio",audio.close)
        if capture:
            await cleanup("Capture",capture.close)
        if server:
            try:
                await server.stop()
            except Exception as exc:
                errors.append(f"Server: {exc}")
        if adb:
            await cleanup("ADB",lambda:adb.close(log))
        if display:
            await cleanup("Display",display.close)
        if tui:
            tui.stop()
            tui = None
        for sig,handler in old_signals.items():
            signal.signal(sig,handler)
        if errors:
            summary = "Session ended with errors:\n"+"\n".join(errors)
            if control is not None:
                control.log(summary)
            else:
                print(summary,file=sys.stderr)
        else:
            summary = "Session stopped; virtual monitor removed and connection cleaned up."
            if control is not None:
                control.log(summary)
            else:
                print(summary)
        if control is not None:
            control.detach()
    return int(bool(errors))


def main(argv=None):
    args=arguments(argv)
    if sys.platform!="win32" or struct.calcsize("P")!=8 or sys.getwindowsversion().build<22000:
        print("Requires Windows 11 x64, interactive desktop and 64-bit Python.",file=sys.stderr)
        return 1
    if sys.version_info < (3,11):
        print("Requires Python 3.11+.",file=sys.stderr)
        return 1
    if args.internet_relay:
        import os,getpass
        if not sys.stdin or not sys.stdin.isatty():
            print("Internet mode requires an interactive console for local viewer approval.",file=sys.stderr)
            return 1
        if not os.environ.get("USB_DISPLAY_RELAY_SECRET"):
            args.relay_secret = getpass.getpass("Trusted relay secret: ")
    return asyncio.run(session(args))


if __name__=="__main__":
    sys.exit(main())
