# USB-Display Desktop — Windows 11 x64

## 1. Try the GUI immediately

Keep your existing working project, Python environment, signed MttVDD driver
and ADB setup. Extract the update into your project folder. Stop any running
USB-Display session, then run from PowerShell:

```powershell
cd USB-Display-Windows
Set-ExecutionPolicy -Scope Process Bypass -Force
.\launch_gui.ps1
```

This launches the native Tkinter window with administrative permissions. No
additional GUI package is needed. If installing from a fresh folder, first
run `install.ps1` and follow `drivers/README.md` for the driver. Do not reinstall
a driver that already works.

For a balanced low-latency configuration, select 1280x720, 90 FPS, bitrate 4500,
NVIDIA NVENC (or Auto), and the automatic/native phone renderer. Check
**Écran tactile** and optionally **Audio du PC**, then click **Démarrer**. Audio and touch must be opted into again after restarting the app. The private pairing link is available via **Copier URL**; do not share it.
If touch is active, use Fullscreen on the phone manually.

- **Actualiser USB:** discover authorized physical USB devices; select a serial
  when more than one is present. An unauthorized phone must be unlocked and
  approve USB debugging first.
- **Démarrer/Arrêter:** create and cleanly remove the extended display.
- **Rouvrir écran**, **Image clé**, **Activer/Couper audio:** live session actions.
- Video settings and touch mode are selected before starting; stop cleanly
  before changing them. Saved settings intentionally do not silently enable
  touch input again on the next application launch.
- The dashboard shows encoded FPS, Android presented/drawn FPS, bitrate,
  USB status, actual encoder, touch/audio state and recent activity.

## 2. Compile the Windows executable

With an existing working `.venv`, run this once:

```powershell
.\build.ps1
```

The script installs PyInstaller into the existing virtual environment, runs
the tests, builds a Windows x64 windowed application and checks the packaged
runtime. It does not install or modify the virtual display driver. If adb.exe
is in a custom location rather than the project's tools folder or PATH:

```powershell
.\build.ps1 -AdbPath "C:\path\to\adb.exe"
```

The executable will be placed at:

```text
dist\USB-Display\USB-Display.exe
```

Double-click it and approve administrator elevation. No PowerShell is needed
for everyday use. Keep the complete `dist\USB-Display` folder, including
`_internal` and `tools`. This is an intentionally one-directory build because
WGC, FFmpeg/PyAV, OpenCV, Tk and ADB are native dependencies.

The locally built EXE is not Authenticode-signed. The third-party signed
MttVDD driver remains separately installed. The executable does not bypass
Windows security checks or driver-signing requirements.

## 3. Build checks and troubleshooting

- The build runs the full Python unit test suite and builds into a fresh
  staging directory. It only promotes the new release if the frozen self-test
  succeeds. A previous release is preserved in a timestamped directory.
- The self-test imports WGC, FFmpeg/PyAV, OpenCV, SoundCard and Win32 APIs,
  encodes a small synthetic video frame with x264, checks the HTML resource,
  invokes `adb version` and creates the actual GUI widgets without starting
  a capture session. See `self-test.json` in the built release.
- If it fails, read the emitted report/warnings in the build staging directory.
  Do not skip this check unless troubleshooting packaging; `-NoSelfTest`
  exists for diagnostics only.
- If the app stops with cleanup errors, copy its journal. The existing
  `drivers\recover.ps1` and driver README cover abandoned sessions.
  Do not remove unrelated physical displays or reverse mappings.
- The app uses the same driver, capture, video packet protocol, native Android
  renderer and touch injection as the CLI. No additional Android app or Wi-Fi.
- The source logic and simulated desktop lifecycle are tested in a Linux
  development workspace. The Windows EXE build, GUI appearance, actual native
  imports and repeated hardware sessions must be verified on Windows.

## 4. Original terminal interface

It remains available:

```powershell
.\run.ps1 --resolution 1280x720 --fps 90 --bitrate 4500 --encoder nvenc --touch
```


## Experimental Internet mode

The separate **Internet…** button asks for your trusted HTTPS relay and its
private secret, then requires a local confirmation and viewer approval.
See [INTERNET.md](INTERNET.md) for deploying the relay and using the link.
The normal USB Démarrer workflow remains unchanged.
