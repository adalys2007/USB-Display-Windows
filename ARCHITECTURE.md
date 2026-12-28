# Original repository audit and migration architecture

## Complete upstream audit

Source: `https://github.com/arko252007-dot/USB-Display`, branch main, commit
`fc1136b47646d8521bfd25ee59add52997f8f6aa`. The complete tracked tree was
cloned and examined before porting. No upstream file was modified.

| Original file(s) | Audit | Windows decision |
| --- | --- | --- |
| virtual_display.py | Monolithic GNOME Mutter DBus Session, RecordVirtual keepalive, connector discovery, RecordMonitor cursor, PipeWire video/audio and GStreamer appsink; ADB, bounded queue, websocket, cleanup | Split platform-specific acquisition, encoder, display lifecycle, audio, ADB, server and orchestration into focused modules. Preserve framing, controls and USB flow. |
| index.html | Self-contained WebCodecs/Canvas/WebGL viewer; session-key pairing and cookie-authenticated /ws, wake lock, fullscreen, decoder recovery and audio scheduling | Retain HTML/CSS/client, small compatible changes as described in README. |
| tui.py | Full-screen ANSI terminal rendering, POSIX termios/select/tty/SIGWINCH, A/O/K/Q | Retain layout and state; Windows console VT mode, msvcrt, resize on render, stop threads before restoring terminal. |
| USB-Display, install.sh | Bash launcher and apt/system Python GI install | PowerShell scripts, local isolated venv, platform tools package. |
| requirements.txt | aiohttp only; Linux multimedia dependencies come from apt | Add wheel-based Windows APIs and media modules; retain aiohttp. |
| CONTRIBUTING.md, CHANGELOG.md, README.md | Confirm exact protocol and original user-facing options | README, ARCHITECTURE, TESTING, driver integration docs. |
| LICENSE | MIT copyright Krish 2026 | Preserve unchanged. |
| .github/workflows/ci.yml, release.yml | Ubuntu syntax verification and tar release | Windows CI workflow for unit/codec checks; ZIP source delivery. |
| .github templates, .gitignore, assets/cli-screenshot.png | Linux bug templates, packaging excludes and promotional screenshot; no runtime code | Use Windows-specific docs and ignore rules; screenshot not redistributed because it depicts GNOME. |

## Data path

Android (Chrome, no APK): private session URL on localhost:8443
  ↕ ADB reverse tcp:8443 → tcp:8443 over physical USB
Windows Python (aiohttp listens strictly on 127.0.0.1)
  ↑ WebSocket binary H.264/Opus
  ↑ PyAV encoder / bounded latest-frame and queue
  ↑ Windows Graphics Capture, verified MttVDD monitor
  ↑ Actual extended Windows desktop (IddCx driver)

Audio path: default Windows speaker endpoint → WASAPI loopback
→ libopus 48 kHz stereo / 960 samples → type 2 WebSocket messages.

## Lifecycle

1. Validate Windows build/Python x64, select authorized physical USB device,
   read model and resolution.
2. Start loopback server and create non-conflicting adb reverse mapping.
   Save Android stay-awake value before setting it.
3. Acquire system-wide MttVDD session mutex; identify one installed disabled
   hardware-ID-matched adapter. Snapshot active physical topology and XML.
4. Supply one custom display mode to MttVDD, enable the PnP device, wait for a
   new unique virtual source (must be non-primary and non-overlapping).
   If it doesn't arrive independently, request extend topology; fail closed
   if the independent target does not appear.
5. Apply resolution/refresh and verify it. Enumerate monitors in same native
   EnumDisplayMonitors order as windows-capture 2.0.1, convert one-based index;
   verify before/after WGC creation. WGC binds the actual monitor capture item.
   Recheck topology during encoding; no fallback to primary capture.
6. Probe encoders with actual frames (IDR and SPS/PPS required). Auto tries
   GPU then CPU, falls back to x264 on runtime encoder failure. Capture only
   latest BGRA frame (repeat static frames at configured cadence).
7. Optional audio from verified render loopback; open Custom Tab with Android
   intent; serve exact original wire protocol.
8. Quit/error: stop producers, send shutdown/close WS, close launched custom
   tab when safely identifiable, restore stay-awake and remove only owned
   reverse, disable display adapter, restore physical topology/XML, release
   mutex, restore console and signal handlers.

The driver integration is documented, not a bundled kernel/UMDF binary.
We intentionally use a maintained signed driver rather than promise an unsigned
custom IDD will load under Secure Boot. This changes the installation model:
administrator and a dedicated disabled MttVDD instance are required.

## Technical sources used

- https://learn.microsoft.com/en-us/windows-hardware/drivers/display/indirect-display-driver-model-overview
- https://github.com/VirtualDrivers/Virtual-Display-Driver (driver source and signed release docs)
- https://github.com/NiiightmareXD/windows-capture (source revision `36d65d2ab74ac0423ff638a74a96615295a5bec9`, pinned Python wheel 2.0.1)
- https://mhammond.github.io/pywin32/win32api__ChangeDisplaySettingsEx_meth.html
- https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-querydisplayconfig
- https://github.com/PyAV-Org/PyAV
- https://github.com/bastibe/SoundCard
- https://developer.android.com/tools/adb
