# Windows 11 x64 indirect display driver integration

USB-Display uses the **real IddCx/UMDF Virtual Display Driver (MttVDD)** from
[VirtualDrivers/Virtual-Display-Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver).
It is not a dummy capture window, a mirror, or a fake software display.
The signed driver is distributed separately by its maintainer, not bundled,
re-signed, or modified by this project. Its MIT license is published upstream.

## Install the official driver (one time)

1. Open the official [Releases page](https://github.com/VirtualDrivers/Virtual-Display-Driver/releases).
   The integration was developed against upstream source revision
   `dc71c439285e29959c10c7597387a713bebdb42d` (MttVDD XML and hardware ID)
   and the 26.12.2 release documentation. Use the corresponding signed x64
   release or a compatible newer release. Do not use an unsigned development build.
2. Download the x64 Virtual Driver Control portable application from the release.
   Check the file publisher/signature in Properties → Digital Signatures, or
   `Get-AuthenticodeSignature .\<downloaded-file>.exe`. Check for the published
   expected signer, a valid signature and any upstream published checksum.
3. Open the control app; use its Dashboard to install the Virtual Display Driver.
   Accept the Windows UAC prompt. The display driver needs administrator
   installation and a trusted catalog. The official signed package is the
   supported path; do not disable Secure Boot, driver signature enforcement
   or memory integrity to install this port.
4. Confirm that Device Manager → Display adapters shows exactly one **Virtual
   Display Driver**. In Settings → System → Display, confirm there is an
   additional display and Windows can extend the desktop to it. If needed,
   set the driver's display count to one in Virtual Driver Control.
5. Close any other program or control utility using this adapter. Dedicate
   it to USB-Display: from **administrator PowerShell** in the project folder,
   execute:

   ```powershell
   .\drivers\prepare.ps1
   ```

   Confirm the prompt. This disables only the identified MttVDD adapter, leaving
   it installed. The virtual monitor should disappear. The script verifies the
   hardware IDs `Root\MttVDD` or `MttVDD` and that Windows reports a signed
   driver; it never disables an arbitrary display adapter.

6. Run `.\run.ps1` from administrator PowerShell. A new display arrives and
   disappears when the session ends. Administrator permission is necessary for
   enabling/disabling the dedicated PnP device and updating the driver XML.
   Running in an interactive desktop session is required, not a service or RDP-only desktop.

### Why enable/disable rather than edit display count to zero?

The referenced MttVDD implementation coerces a zero monitor count to one.
The dedicated disabled adapter provides a deterministic no-monitor baseline.
At runtime the application checks its PnP problem code (22 = disabled),
backs up its settings, defines exactly one custom mode, then enables the device.
It waits for an independent, non-primary display, applies its requested mode
and verifies its width, height and refresh rate. A request that cannot be
satisfied fails instead of streaming another output.

This project deliberately refuses an already-enabled MttVDD adapter or more
than one matching adapter. Do not run Sunshine, VDD control software or other
display software against the dedicated device concurrently.

## Configuration and cleanup

VDD reads `vdd_settings.xml` in the directory specified by
`HKLM\SOFTWARE\MikeTheTech\VirtualDisplayDriver`, value `VDDPATH`;
otherwise it uses `C:\VirtualDisplayDriver`.

USB-Display writes a one-monitor SDR/RGB session configuration with the requested
resolution and refresh rate (at least 60 Hz; configured streaming FPS may be lower).
The existing XML bytes are backed up to
`vdd_settings.usb-display-backup.json` in the same directory. On normal stop,
the application stops capture, disables the adapter, restores the previously
active Windows display topology, restores the XML bytes, and removes the backup.
The driver remains installed but disabled, which is intentional. The monitor
it created no longer exists as an active display.

## Recovery after a crash, forced termination or power loss

1. Close all USB-Display processes.
2. Open administrator PowerShell and run:

   ```powershell
   .\drivers\recover.ps1
   ```

   Confirm the prompt. It checks the stored PnP instance hardware ID, disables
   that device and restores the original XML. It does not delete the driver.
3. Recheck Settings → System → Display for correct physical monitor arrangement.
   The original active topology snapshot is held in memory and cannot be
   reapplied automatically after an abrupt process kill.
4. If the phone disconnected before cleanup, reconnect it and remove the
   USB-Display reverse mapping if still present:
   `adb -s SERIAL reverse --remove tcp:8443`. Replace the serial/port as needed.
   Check Developer options → Stay awake, and restore its previous value.

If Windows reports a missing/invalid driver or graphics failure, use the
upstream troubleshooting guide before trying another release. If the physical
screen becomes unusable, consult the upstream Safe Mode/uninstall instructions.
Do not edit the driver registry or disable your physical GPU.

## Upstream technical references

- [Microsoft — indirect display driver model](https://learn.microsoft.com/en-us/windows-hardware/drivers/display/indirect-display-driver-model-overview)
- [MttVDD INF and driver source](https://github.com/VirtualDrivers/Virtual-Display-Driver/tree/dc71c439285e29959c10c7597387a713bebdb42d/Virtual%20Display%20Driver%20%28HDR%29)
- [Microsoft — SetDisplayConfig](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setdisplayconfig)
- [Microsoft — QueryDisplayConfig](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-querydisplayconfig)
