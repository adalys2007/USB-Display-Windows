"""ADB transport restricted to physically connected USB devices."""
from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import subprocess
import time
from runtime_support import app_dir, run_external


@dataclass(frozen=True)
class Device:
    serial: str
    state: str
    usb: bool


def parse_devices(output):
    devices = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[0] in ("List", "*", "adb:"):
            continue
        # adb devices -l exposes usb:<bus/path> for genuine USB transports.
        usb = any(p.startswith("usb:") for p in parts[2:])
        devices.append(Device(parts[0], parts[1], usb))
    return devices


class ADB:
    def __init__(self, executable=None):
        local = app_dir() / "tools" / "platform-tools" / "adb.exe"
        self.exe = executable or (str(local) if local.is_file() else shutil.which("adb"))
        if not self.exe:
            raise RuntimeError("ADB not found; run install.ps1 or install Android platform-tools.")
        self.serial = None
        self.port = None
        self.pairing_token = None
        self.owns_reverse = False
        self.old_awake = None
        self.opened = False
        self.launch_at = 0.0
        self.tap = (400, 400)

    def run(self, *args, selected=True, timeout=8, check=True):
        cmd = [self.exe]
        if selected and self.serial:
            cmd += ["-s", self.serial]
        try:
            result = run_external(cmd + list(args), stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            if self.pairing_token and any(self.pairing_token in arg for arg in args):
                raise RuntimeError("ADB browser launch failed or timed out") from None
            raise
        if check and result.returncode:
            detail = "ADB " + " ".join(args) + ": " + (result.stderr or result.stdout).strip()
            if self.pairing_token:
                detail = detail.replace(self.pairing_token, "[redacted]")
            raise RuntimeError(detail)
        return result.stdout.strip()

    def discover(self):
        devices = parse_devices(self.run("devices", "-l", selected=False))
        usb = [d for d in devices if d.usb]
        if not usb:
            # Some Windows ADB builds omit usb: from devices -l. -d selects
            # an actual USB transport, never a Wi-Fi or emulator transport.
            try:
                probe = run_external([self.exe,"-d","get-serialno"],stdin=subprocess.DEVNULL,
                    capture_output=True,text=True,timeout=5,check=True).stdout.strip()
                usb = [d for d in devices if d.serial == probe and d.state == "device"]
            except (subprocess.SubprocessError,OSError):
                pass
        return devices, usb

    def select(self, serial=None):
        devices, usb = self.discover()
        if serial:
            usb = [d for d in usb if d.serial == serial]
        ready = [d for d in usb if d.state == "device"]
        if len(ready) != 1:
            if len(ready) > 1:
                raise RuntimeError("Multiple USB devices: specify --serial " + ", ".join(d.serial for d in ready))
            states = ", ".join(f"{d.serial}: {d.state}" for d in usb or devices)
            raise RuntimeError("No authorized physical USB device. Unlock Android, allow USB debugging, "
                               "check OEM USB driver and cable. ADB: " + (states or "none"))
        self.serial = ready[0].serial
        return self.serial

    def details(self):
        manufacturer = self.run("shell", "getprop", "ro.product.manufacturer")
        model = self.run("shell", "getprop", "ro.product.model")
        name = re.sub(r"[^\w .+\-]", "", f"{manufacturer} {model}").strip()[:80]
        raw = self.run("shell", "wm", "size")
        match = re.findall(r"(?:Physical|Override) size:\s*(\d+)x(\d+)", raw)
        if match:
            w, h = map(int, match[-1])
            self.tap = (min(w,h)//2, min(w,h)//2)
            return name or self.serial, (max(w,h) & ~1, min(w,h) & ~1)
        return name or self.serial, (1920, 1080)

    def reverse(self, port):
        remote = f"tcp:{port}"
        mappings = [line.split()[-2:] for line in self.run("reverse", "--list").splitlines() if line.strip()]
        # Never take over an unrelated tunnel, even if its destination looks identical.
        if any(items[0] == remote for items in mappings if len(items) == 2):
            raise RuntimeError(f"ADB reverse {remote} already exists; choose --port or remove it yourself.")
        self.port = port
        self.run("reverse", "--no-rebind", remote, remote)
        self.owns_reverse = True

    def keep_awake(self, log=print):
        """Best effort only: some Android builds deny WRITE_SECURE_SETTINGS."""
        if self.old_awake is not None:
            return True
        try:
            previous = self.run("shell", "settings", "get", "global", "stay_on_while_plugged_in")
            if previous != "null" and not previous.isdigit():
                raise RuntimeError("Unexpected Android stay-awake setting")
            existing = 0 if previous == "null" else int(previous)
            # Preserve other charging-mode flags; USB is bit 2.
            if existing & 2:
                return True
            desired = str(existing | 2)
            self.run("shell", "settings", "put", "global", "stay_on_while_plugged_in", desired)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            log("Android stay-awake not changed; continuing USB display. "
                "Enable Stay awake manually in Developer options if needed. "
                + str(exc).splitlines()[0])
            return False
        # Restore only a setting we actually changed successfully.
        self.old_awake = previous
        return True

    def display_url(self, renderer="auto", decoder="hw"):
        if renderer not in ("auto","native","canvas","gl","raf") or decoder not in ("hw","auto","sw"):
            raise ValueError("Unknown Android playback profile")
        if self.pairing_token:
            from streaming_server import pairing_url
            return pairing_url(self.port,self.pairing_token,renderer,decoder)
        base = f"http://localhost:{self.port}"
        # One safe query value avoids shell metacharacters in remote am start.
        return base if (renderer, decoder) == ("auto","hw") else f"{base}/?profile={renderer}-{decoder}"

    def open(self, renderer="auto", decoder="hw"):
        url = self.display_url(renderer, decoder)
        self.run("shell", "input", "keyevent", "KEYCODE_WAKEUP")
        args = ("shell","am","start","-a","android.intent.action.VIEW","-d",url)
        # A null SESSION binder is the Custom Tabs launch convention.
        try:
            out = self.run(*args, "-p", "com.android.chrome",
                           "--esn", "android.support.customtabs.extra.SESSION")
            if "Error:" in out or "Exception" in out:
                raise RuntimeError(out.replace(self.pairing_token, "[redacted]") if self.pairing_token else out)
        except RuntimeError:
            out = self.run(*args)
            if "Error:" in out or "Exception" in out:
                raise RuntimeError(out.replace(self.pairing_token, "[redacted]") if self.pairing_token else out)
        self.opened = True
        self.launch_at = time.monotonic()

    def fullscreen(self):
        # Only inject a tap while the launched browser/custom tab remains focused.
        if not self.opened or time.monotonic() - self.launch_at > 20:
            return
        focus = self.run("shell","dumpsys","window","displays")
        if any("mCurrentFocus" in line and
               "CustomTabActivity" in line
               for line in focus.splitlines()):
            self.run("shell", "input", "tap", str(self.tap[0]), str(self.tap[1]))

    def close(self, log=print):
        # Best effort on disconnect; independent steps must still run.
        errors = []
        def attempt(action):
            try:
                action()
            except Exception as exc:
                errors.append(str(exc))
                log(f"ADB cleanup: {exc}")
        if self.opened:
            def close_tab():
                focus = self.run("shell", "dumpsys", "window", "displays")
                if any("mCurrentFocus" in line and "CustomTabActivity" in line
                       for line in focus.splitlines()):
                    self.run("shell","input","keyevent","KEYCODE_BACK")
                    self.run("shell","input","keyevent","KEYCODE_HOME")
                else:
                    log("Browser focus changed or normal tab used; no unrelated tab was closed.")
            attempt(close_tab)
            self.opened = False
        if self.old_awake is not None:
            old = self.old_awake
            attempt(lambda: self.run("shell","settings","delete","global","stay_on_while_plugged_in")
                    if old == "null" else self.run("shell","settings","put","global","stay_on_while_plugged_in",old))
            self.old_awake = None
        if self.owns_reverse:
            attempt(lambda: self.run("reverse","--remove",f"tcp:{self.port}"))
            self.owns_reverse = False

        return not errors
