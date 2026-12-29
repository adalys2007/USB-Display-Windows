# USB-Display — Windows 11 port

A Windows 11 x64 port of
[arko252007-dot/USB-Display](https://github.com/arko252007-dot/USB-Display),
original commit `fc1136b47646d8521bfd25ee59add52997f8f6aa`. Android acts as an
**independent extended monitor** over a physical USB cable, with no APK,
no Wi-Fi and no HDMI dummy plug. The host's primary desktop is never a
capture fallback.

**Validation status:** The core extended-monitor, high-FPS and touch workflow
was tested on physical Windows/Android hardware during development. The current
public source revision adds security and desktop packaging changes; repeat the
physical acceptance tests before distributing binaries. Automated Python and
JavaScript regression tests are included.
The initial implementation was developed in a Linux sandbox. See TESTING.md for executed tests and
the physical acceptance procedure. This is a source release, not a certified
driver or a verified Windows installer executable.

## Experimental Internet mode (feature branch)

See [INTERNET.md](INTERNET.md) to deploy a private HTTPS/WSS relay, connect a
browser over a different network, and approve the viewer locally on Windows.
USB remains the default stable transport. Internet mode requires a trusted
relay; it is not WebRTC or end-to-end encrypted against the relay operator.

## Quick start

### Requirements

- Windows 11 x64 (build 22000 or later), interactive console session.
- 64-bit Python 3.11 or newer; Python 3.12 recommended.
- Administrator access for driver operations.
- One dedicated signed MttVDD driver instance, configured as described below.
- Android phone/tablet with USB debugging, authorized for this PC.
- USB data cable and current Chrome/Chromium with H.264 and Opus WebCodecs support.
- Windows desktop playback endpoint (only needed for optional audio).
- Internet to install dependencies and the driver; not for normal operation.

### 1. Install Python dependencies and ADB

Clone this repository or extract the entire source archive. In PowerShell, navigate to the extracted folder:

```powershell
cd USB-Display-Windows
.\install.ps1
```

If local execution policy blocks scripts, use **process-scoped** policy only
after inspecting the scripts:

```powershell
Set-ExecutionPolicy -Scope Process RemoteSigned
.\install.ps1
```

The installer creates `.venv`, installs Windows x64 Python dependencies,
downloads official Google Platform Tools if ADB is not already found, and
runs automated tests. It does not change system-wide PowerShell policy or
install an unsigned driver. Use `-Python 'C:\path\to\python.exe'` to choose
Python explicitly, or `-SkipAdbDownload` if providing your own ADB.
Android OEM Windows USB drivers may be required for certain phones.
Official platform tools: https://developer.android.com/tools/releases/platform-tools

### 2. Install and prepare the signed IDD

Follow [drivers/README.md](drivers/README.md) to install the official x64
Virtual Display Driver using Virtual Driver Control. This step is mandatory.

From **administrator PowerShell** in this folder, run:

```powershell
.\drivers\prepare.ps1
```

The existing IDD must be disabled before each normal session. The app will
enable it when streaming begins and disable it on clean shutdown. Never
disable an active physical graphics adapter; the script selects only MttVDD.

### 3. Connect Android

- Android Settings → About phone: tap Build number seven times.
- Enable USB debugging in Developer options.
- Connect a data-capable USB cable, unlock the phone, and allow the debugging prompt.
- Ensure Chrome is installed. Turn Wi-Fi off to check the USB-only operation.
- You may disable mobile data too; neither is needed.
- For multiple devices, find their serials with
  `.\tools\platform-tools\adb.exe devices -l` (or `adb devices -l` if on PATH).

### 4. Launch Windows USB-Display (administrator PowerShell)

```powershell
.\run.ps1
```

Examples:

```powershell
.\run.ps1 --resolution 1280x720 --fps 30 --bitrate 3000
.\run.ps1 --resolution 1920x1080 --fps 60 --bitrate 8000 --audio
.\run.ps1 --serial ABC123 --encoder x264 --port 8444
.\run.ps1 --audio --no-tui --no-open
```

Windows Settings → System → Display should now show a new extended display.
Use Windows **Identify**, drag Notepad or another application to the new
screen, then look at Android. The primary desktop remains independent.
If the browser does not open automatically, press O to reopen it, or use the GUI
**Copier URL** button. For manual CLI pairing, run with `--no-open --no-tui`
and enter the private, per-session URL shown in the console on the phone.
The bare localhost URL no longer grants access. Do not share the pairing URL.
Tap the viewer to
enter fullscreen and unlock playback audio when Chrome requires a user gesture.
Press Q or Ctrl+C to end the session.

## Desktop application

For a native graphical interface, launch `.\launch_gui.ps1` after installation.
Build a local Windows executable with `.\build.ps1`. See [DESKTOP.md](DESKTOP.md)
for the GUI, packaging checks and limitations.

## Controls

| Key | Operation |
| --- | --- |
| A | Toggle Windows playback-only Opus audio |
| O | Reopen display URL on selected phone |
| K | Request an H.264 IDR keyframe |
| Q / Ctrl+C | Stop, remove the active virtual monitor, restore settings |

The original full-screen ANSI dashboard is ported to Windows console virtual
terminal sequences and `msvcrt` key handling. `--no-tui` prints plain logs
and supports Ctrl+C (single-key shortcuts require the TUI).

## Command line

| Option | Default | Purpose |
| --- | --- | --- |
| --resolution | auto | Android size in landscape, or even WxH from 320×240 to 7680×4320 |
| --fps | 30 | Target streaming FPS, 1–120 |
| --bitrate | 4000 | H.264 target kbps, 100–50000 |
| --encoder | auto | Try NVENC, QSV, AMF, then x264; select one explicitly if desired |
| --serial | none | Target USB Android serial; required when multiple detected |
| --touch | off | Enable native Windows touch injection only on the verified virtual display |
| --audio | off | Start playback-only WASAPI audio; optional |
| --port | 8443 | Loopback HTTP/WS port and ADB reverse port |
| --no-open | off | Do not automatically launch or inject fullscreen taps |
| --phone-renderer | auto | Try native video presentation, with Canvas 2D fallback; alternatives native, canvas, gl, raf |
| --phone-decoder | hw | Android WebCodecs decoder preference: hw, auto, sw; does not guarantee the decoder implementation |
| --no-tui | off | Plain logs |
| --adb | auto | Explicit adb.exe path |

Resolution auto uses Android's effective size (override if present, otherwise
physical), sorted landscape and rounded down to even dimensions.
The real display refresh rate is configured to max(60, FPS), while capture
and encoding are paced at target FPS. Actual throughput depends on GPU, CPU,
phone decoder and cable. 720p/30 and 1080p/30 are good starting points.

## Project structure

```text
USB-Display-Windows/
├── main.py                  async orchestration, signals, cleanup
├── virtual_display.py       IDD lifecycle, settings transaction, rollback
├── windows_display.py      Win32 display selection, mode and topology
├── windows_capture.py      Windows Graphics Capture of the verified target
├── windows_audio.py        WASAPI render endpoint loopback
├── adb_manager.py          USB-only device selection and reverse lifecycle
├── streaming_server.py     aiohttp HTTP/WS, framing, congestion handling
├── encoder.py              PyAV H.264 and raw Opus
├── tui.py                  Windows port of original terminal dashboard
├── index.html              original-compatible browser client
├── requirements.txt
├── install.ps1
├── run.ps1
├── README.md
├── ARCHITECTURE.md
├── TESTING.md
├── LICENSE
├── drivers/
│   ├── README.md
│   ├── prepare.ps1
│   └── recover.ps1
└── tests/
    ├── test_core.py
    ├── browser_smoke.py
    └── hardware_smoke.py
```

## Wire compatibility

The exact original binary packet header is `struct.Struct("<BQ")`
(9 bytes, little endian). Timestamp unit: microseconds.
Payload: one H.264 Annex-B access unit, or one 20 ms raw Opus packet.
No container, base64, JSON video envelope or new network transport is used.

| Type | Payload |
| --- | --- |
| 0 | H.264 delta access unit |
| 1 | H.264 IDR keyframe including SPS and PPS |
| 2 | Raw Opus, 48 kHz stereo, 20 ms |

GET /pair/{token}/{profile} validates a fresh random session key, sets an
HttpOnly/SameSite=Strict cookie, and redirects to a clean URL. GET / serves
index.html only to authorized clients; GET /ws also requires an exact local
Host and Origin and the valid session cookie. See [SECURITY.md](SECURITY.md).
Server text: `audio:on`, `audio:off`, `shutdown`.
Client text: `keyframe`, `need_fullscreen`.
The server binds only `127.0.0.1` and supports one browser viewer.
A congested queue drops stale data and requests a fresh IDR, never arbitrarily
transmits dependent delta frames after dropping a GOP.

The original browser's WebCodecs, WebGL, Wake Lock, status and full-screen controls
remain. Changes are limited to actual SPS codec detection for Windows encoders,
unknown packet rejection, decoder recovery, and stopping reconnects after shutdown.

## Audio behavior

WASAPI captures the exact current default **playback/render endpoint** as a
loopback endpoint (verified via ID and loopback flag). It does not select a
microphone or change the default Windows sound device. The PC can therefore
continue playing through its existing speakers while Android plays the streamed
copy. If it has a headset attached, loopback follows the selected default
playback endpoint at the instant audio starts. Toggle off/on after changing
the default playback device. Mute physical speakers at the hardware level if
you want to avoid hearing two copies; muting the Windows endpoint itself can
also mute its loopback signal.

## Troubleshooting

| Problem | Action |
| --- | --- |
| No ADB device / unauthorized | Data cable, unlock phone, accept RSA prompt, install OEM USB driver if required. Run adb devices -l. |
| ADB reports multiple devices | Use --serial SERIAL. Wi-Fi and emulator transports are refused. |
| USB reverse already exists | Use a different port or remove the conflicting mapping yourself. The app intentionally never overwrites another mapping. |
| MttVDD not found or not disabled | Follow drivers/README.md; use the signed x64 driver and run drivers/prepare.ps1 for the dedicated instance. |
| Virtual display not attached / duplicated | In Windows display settings choose Extend, confirm the official driver works; restart the app. It refuses to capture a clone. |
| Requested resolution not applied | Try 1280x720 or 1920x1080. Check the driver's XML config path and version; try a conventional 60 Hz/30 FPS mode. |
| WGC session produces no frames | Use the interactive desktop; unlock Windows, update GPU driver and Windows. Try SDR 720p. No primary-screen fallback is provided. |
| Hardware encoder unavailable | Use --encoder x264 or --encoder auto. An advertised hardware codec may fail at startup because the GPU/runtime lacks support. |
| Black screen on phone | Use current Chrome, test 720p/30, press K, and ensure the port and reverse mapping match. Reopen the paired browser or use the private session URL. Protected content may be black by design. |
| Audio not audible | Press A, tap viewer to unlock audio, choose a stereo Windows default playback endpoint, toggle off/on, verify Windows audio plays locally. |
| Phone disconnected | Reconnect USB; launch a new session. If abrupt disconnect prevented restoration, check Stay awake and remove stale reverse mapping. |
| Shutdown left monitor visible | Close app, run drivers/recover.ps1 elevated. A forced kill cannot run Python finally clauses. |
| Normal browser tab left open | Some browsers ignore Custom Tab intents; close that tab manually. The app avoids forcibly terminating unrelated apps. |

## Safety and limits

- No bypass of Windows driver signature policies.
- VDD is an external dependency that must be installed separately.
- ADB authorizes a trusted PC; revoke USB debugging authorization if no longer needed.
- Only one stream and one virtual display per running instance. Multiple connected
  Android devices can be selected with --serial but simultaneous multi-device
  streaming is not offered (same as original).
- Force-killing, crashing or pulling the cable can prevent a complete automatic
  restoration; use recovery instructions. Ordinary shutdown paths are implemented.
- Optional native touch input via `--touch` (view-only by default); no microphone capture or wireless transport.
- High resolution/FPS is best-effort because H.264 levels, GPU drivers, phone
  hardware and WGC may impose limits.

## License and credits

MIT, original license retained in LICENSE. Original author: Krish (2026).
Original source: [USB-Display](https://github.com/arko252007-dot/USB-Display).
Driver: [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver),
maintained by MikeTheTech and contributors. Capture:
[windows-capture](https://github.com/NiiightmareXD/windows-capture).
Encoding: [PyAV](https://github.com/PyAV-Org/PyAV). Playback capture:
[SoundCard](https://github.com/bastibe/SoundCard). These third-party dependencies
are installed separately under their own licenses.


### Android playback diagnostics (FPS V3)

The binary H.264/Opus WebSocket framing is unchanged. `--no-tui` prints
PC encode/send FPS, browser receive/decode/draw FPS, queue pressure, keyframe
requests and the selected renderer. Native media track presentation is used
when available; it avoids per-frame JavaScript canvas texture uploads. If
unsupported or stalled, the client falls back to immediate Canvas 2D drawing.
The `drawn` metric is video frames presented to the compositor in native mode,
and draw calls in canvas modes; it is not a hardware display refresh measurement.
The `pref` label reports a WebCodecs acceleration preference, not confirmed
hardware decoding.

Start with:

```powershell
.\run.ps1 --resolution 1280x720 --fps 60 --bitrate 3000 --encoder nvenc --no-tui
```

If the phone receives 60 FPS but decoding/drawing is slower, compare the
following modes one at a time. Refresh the phone browser after updates.

```powershell
.\run.ps1 --resolution 1280x720 --fps 60 --bitrate 3000 --encoder nvenc --phone-renderer canvas --no-tui
.\run.ps1 --resolution 1280x720 --fps 60 --bitrate 3000 --encoder nvenc --phone-decoder sw --no-tui
.\run.ps1 --resolution 960x540 --fps 60 --bitrate 1800 --encoder nvenc --no-tui
```

Android Chrome must support WebCodecs. Native presentation requires
MediaStreamTrackGenerator; detection and Canvas fallback are handled at runtime.
Canvas and software decoding are diagnostic alternatives, not guaranteed faster.
`node tests/test_browser_client.js` verifies logic with mocked browser APIs;
`python tests/browser_smoke.py --channel chrome` requires Playwright and real
Chrome and checks actual playback. Windows/Android testing is still necessary.


### Touchscreen control

Use the optional flag on your existing stable native-renderer configuration:

```powershell
.\run.ps1 --resolution 1280x720 --fps 90 --bitrate 4500 --encoder nvenc --touch
```

Touch input is **off by default**. The dashboard reports Touch (virtual monitor)
when the Windows injection context is ready; the Android viewer shows Touch ON.
Tap the viewer's Fullscreen button manually when using touch. The automatic
ADB fullscreen tap is intentionally disabled in touch mode, so it cannot
accidentally inject a click onto the PC.

- Tap to focus/activate controls. Slide a finger for touch gestures and
  title-bar dragging. In touch-aware apps, two fingers can scroll or pinch.
  Windows/app settings determine long-press and gesture behavior.
- The video content rectangle is mapped to the extended desktop's physical
  pixels, including negative coordinates and letterboxing.
- Only the verified virtual monitor accepts contact locations. Contact release
  occurs on disconnect, browser focus loss, resize, shutdown or a stale-input
  watchdog. The worker is independent of the video encoder/stream.
- Up to ten simultaneous contacts are supported. Windows native touch injection
  does not promise every legacy Win32 application will handle multitouch.
- Windows API initialization/injection failures are reported; video continues
  in view-only mode. A secure desktop/UAC prompt is not an intended target.

No new Android app, Wi-Fi, Windows driver or Python dependency is needed.
The original binary audio/video protocol is unchanged; opt-in touch snapshots
use authenticated WebSocket text messages within the existing USB reverse
connection.


## Native desktop application

The optional Tkinter desktop interface reuses the same verified driver,
capture, encoder, ADB, WebSocket, audio and touch engine. See
[DESKTOP.md](DESKTOP.md) for the GUI launch and Windows EXE build.
The CLI and original run.ps1 continue to work unchanged.

```powershell
.\launch_gui.ps1
.\build.ps1
```

Build output: `dist\USB-Display\USB-Display.exe`. Keep the whole release
directory with its native dependencies and Android Platform Tools.
