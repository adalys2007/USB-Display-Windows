# Verification and testing

## What was executed during development

Development host: Linux x64, Python 3.12.16, PyAV 18.1.1.
The user-requested target is Windows 11 x64, which is not attached to this
development environment. Therefore the test log is evidence of portable
components and simulated OS boundaries, not physical Windows validation.

- Python syntax compilation: PASS.
- JavaScript syntax (original-compatible HTML client): PASS.
- CLI help: PASS.
- 42 automated unittest cases: PASS (including pairing, origin rejection,
  stale session rejection, control throttling, touch and desktop lifecycle).
- JavaScript client regression tests: PASS (native presentation, fallback,
  decoder preferences, overload, statistics, multi-touch and cleanup).
- Actual x264 encoding of BGRA samples into Annex-B IDR/delta packets,
  verification of SPS/PPS and decoding via FFmpeg: PASS.
- Actual libopus encoding/decoding of 48 kHz stereo 960-sample chunks: PASS.
- Live local aiohttp HTTP/WS, 9-byte header, control text, single viewer,
  auth/origin checks, bounded queues, keyframe/Opus delivery and shutdown: PASS.
- Windows x64 binary wheels for Python 3.11+ were located and downloaded:
  av 18.1.1 and windows-capture 2.0.1. They were inspected, not executed here.
- Browser integration attempt: BLOCKED. The Chromium launcher exists but its actual executable is missing;
  a previous Playwright browser CDN download returned 403. No actual browser playback
  claim is made.
- Actual PnP, display arrangement, WGC, USB transport, WASAPI, GPU encoders,
  Android Chrome, PowerShell execution: NOT RUN. Require Windows and Android.
  The included Windows CI workflow can check syntax and unit tests; it cannot
  substitute for the physical tests.

## Repeat the portable tests

From the extracted folder after running install.ps1:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q .
.\run.ps1 --help
```

The script includes mocks for ADB and PnP operations, not mocked codec or
WebSocket tests.

## Physical smoke test (required before declaring Windows port working)

Use an actual Windows 11 x64 PC, the dedicated signed IDD installed and disabled
as described in drivers/README.md, a USB-authorized Android 12+ device with
a current Chromium browser. A lower Android version may work if the browser
supports required WebCodecs APIs.

From an elevated PowerShell:

```powershell
.\.venv\Scripts\python.exe .\tests\hardware_smoke.py --encoder x264
# repeat with hardware probing:
.\.venv\Scripts\python.exe .\tests\hardware_smoke.py --encoder auto
```

Add --serial SERIAL for multiple devices. The smoke creates a genuine 1280×720
extended display, starts real WGC capture and H.264 encoding, installs a USB
reverse mapping, serves the real HTML viewer, starts WASAPI and measures
video/audio delivery to Android. It requires manual confirmation of actual
pixels and audible playback. It verifies adapter disablement, absence of
MttVDD monitors, original XML restoration and ADB reverse/stay-awake cleanup.

| Requested stage | Physical acceptance criterion |
| --- | --- |
| 1. ADB detection | authorized physical Android selected; reject Wi-Fi/emulator/unauthorized transport |
| 2. Reverse connection | adb -s SERIAL reverse --list contains tcp:<port> → tcp:<port>; Android connects with Wi-Fi off |
| 3. Monitor creation | Device Manager IDD enabled, additional screen visible in System → Display |
| 4. Extended display | Windows Identify reports separate display; drag Notepad there, only Android displays Notepad; main monitor unchanged |
| 5. Video capture | move mouse/window on virtual monitor; Android shows correct motion, no primary mirror |
| 6. H.264 | dashboard shows real working encoder; press K and observe immediate recovery; repeat --encoder auto/x264 |
| 7. WebSocket | real viewer connects; FPS and throughput update; second viewer refused |
| 8. Android playback | actual separate desktop rendered on Chrome; tap fullscreen, bars disappear where browser permits |
| 9. Audio | press A, play ordinary Windows sound, hear it on phone; A disables playback. Talk into microphone with playback silent: no voice captured |
| 10. Shutdown | press Q and also test Ctrl+C; virtual screen disappears; driver remains disabled; original XML/stay-awake restored, owned reverse removed |

Record GPU model, driver version, Windows build, Python version, VDD version,
Android model/browser and exact commands. Start 720p/30, then 1080p/30, 60 FPS,
auto resolution, hardware encoders individually and multiple USB serials.
Stop and use the recovery guide if a stage fails.

## Optional actual browser smoke

On a machine with internet access and a browser supporting H.264 WebCodecs:

```powershell
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe .\tests\browser_smoke.py
# Use already-installed Google Chrome or Edge if bundled Chromium lacks H.264:
.\.venv\Scripts\python.exe .\tests\browser_smoke.py --channel chrome
```

This uses synthetic video/audio but actual WebSocket and WebCodecs decoding.
It is not a substitute for real Android playback or USB capture.

## Failure and resource-cleanup tests

- Launch with no phone, unauthorized phone or a pre-existing reverse port:
  fail before touching the virtual driver.
- Use --encoder x264 and then an unavailable explicit hardware encoder:
  fail safely and check driver/tunnel removal.
- Disconnect USB during running session: code notices invalid device state and
  attempts to clean Windows resources. Reconnect phone and restore any Android
  state which could not be restored while cable was disconnected.
- Change resolution or move monitor while streaming: session refuses capture
  after topology change instead of silently switching to primary display.
- Close browser/reopen: verify fresh keyframe and dashboard reconnection.
- Kill process only when safe to do so, then test drivers/recover.ps1 (elevated);
  recheck physical display arrangement and ADB state manually.


## Optional native touch (Windows/Android hardware)

Run with `--touch` and the known-good native-renderer settings. Verify:

1. A tap in the center and near all four edges selects the corresponding
   content on the virtual display. Taps in black letterbox bars do nothing.
2. Drag a window title bar, select controls, scroll a touch-aware app, and
   test two-finger pinch in an application that supports pinch.
3. Rotate the phone: old contacts cancel and coordinate mapping is recalculated.
4. Hold a finger down, then disconnect USB or stop the session. No contact
   should remain held. Check that the virtual monitor is removed.
5. Relaunch without `--touch`: the phone is view-only.
6. Compare the existing FPS telemetry with and without touch.

Automated logic coverage: `python -m unittest discover -s tests -p "test_*.py"`
and `node tests/test_browser_client.js`. The Windows API boundary is mocked
in these tests; real Windows touch/gesture validation is still required.


## Desktop interface and Windows EXE

- Source: `launch_gui.ps1` opens the native UI with elevation. Verify settings,
  ADB refresh, selection of multiple devices and the ready/starting/running/
  stopping/error states.
- Start a session in 720p/90 FPS and check the actual phone presentation metric
  and touch checkbox against the existing CLI behavior.
- During playback, exercise Reopen, Audio ON/OFF and Force keyframe. Press Stop
  during startup and while streaming; the GUI must remain open during cleanup.
- Close the window while running; confirm shutdown and do not terminate the
  process before driver and USB cleanup. If cleanup fails, preserve the log.
- Build with `build.ps1` on Windows. The frozen application runs an import,
  H.264 encoding, ADB version, resource and actual Tk construction self-test
  before promoting the release. It intentionally does not enable the display.
- Double-click the produced EXE on the same prepared Windows machine, launch
  and stop two sessions consecutively. Verify no unexpected monitor, reverse
  mapping, stuck contact or driver backup remains.
- Unit tests include a mocked actual session running through the GUI bridge.
  They exercise startup, cancellation before launch, runtime commands,
  settings validation and cleanup. Hardware/UI verification still requires
  real Windows 11 and Android.


## Experimental Internet mode

Run the same full suite (48 cases in the Internet branch) and the browser
client Node test. `tests/test_internet.py` checks TLS, relay authorization,
one-use pairing, 30-second local approval gating, actual bidirectional
WebSocket packet forwarding, host and viewer teardown, and simulated
Windows boundary cleanup without ADB. The TLS test uses an ephemeral private
test certificate (OpenSSL is required for this case). See INTERNET.md for
external-network and Windows/Android hardware acceptance.
