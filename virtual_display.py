"""Session-scoped integration with the signed MttVDD indirect display adapter."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import time
from runtime_support import run_external
import xml.etree.ElementTree as ET
from windows_display import (monitors, wait_virtual, set_mode, refresh_rate, extend,
                             snapshot_topology, restore_topology)


def powershell(script):
    p = run_external(["powershell.exe","-NoProfile","-NonInteractive","-Command",script],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, timeout=40)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip())
    return p.stdout.strip()


def find_adapter():
    # Hardware ID, not a loosely matching substring or display-class wildcard.
    data = powershell(r"""$ErrorActionPreference='Stop'
$d=@(Get-PnpDevice -Class Display -PresentOnly | Where-Object {
  $h=(Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName 'DEVPKEY_Device_HardwareIds').Data
  ($h -contains 'Root\MttVDD') -or ($h -contains 'MttVDD')
} | ForEach-Object {
  [pscustomobject]@{id=$_.InstanceId; problem=[int](Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName 'DEVPKEY_Device_ProblemCode').Data}
})
ConvertTo-Json -InputObject $d -Compress
""")
    devices = json.loads(data)
    if len(devices) != 1:
        raise RuntimeError(f"Install exactly one dedicated signed MttVDD adapter (found {len(devices)}). See drivers/README.md.")
    return devices[0]


def toggle_adapter(instance, enable):
    # Instance ID is obtained from PnP; single-quote escape for PowerShell.
    literal = "'" + instance.replace("'", "''") + "'"
    cmd = "Enable-PnpDevice" if enable else "Disable-PnpDevice"
    powershell(f"$ErrorActionPreference='Stop'; {cmd} -InstanceId {literal} -Confirm:$false")


def config_path():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\MikeTheTech\VirtualDisplayDriver") as key:
            value, _ = winreg.QueryValueEx(key, "VDDPATH")
    except FileNotFoundError:
        value = r"C:\VirtualDisplayDriver"
    return Path(value) / "vdd_settings.xml"


def session_config(original, width, height, hz):
    root = ET.fromstring(original) if original else ET.Element("vdd_settings")
    if root.tag != "vdd_settings":
        raise RuntimeError("Unrecognized VDD XML configuration")
    def section(name):
        el = root.find(name)
        return el if el is not None else ET.SubElement(root, name)
    def put(parent, name, value):
        child = parent.find(name)
        if child is None:
            child = ET.SubElement(parent, name)
        child.text = str(value)
    put(section("monitors"), "count", 1)
    put(section("gpu"), "friendlyname", "default")
    modes = section("resolutions")
    modes.clear()
    mode = ET.SubElement(modes, "resolution")
    for key, value in (("width",width),("height",height),("refresh_rate",hz)):
        put(mode,key,value)
    glob = section("global")
    glob.clear()
    put(glob, "g_refresh_rate", hz)
    put(section("colour"), "HDRPlus", "false")
    put(section("colour"), "SDR10bit", "false")
    put(section("edid"), "CustomEdid", "false")
    put(section("edid"), "CustomDisplayId", "false")
    put(section("colour"), "ColourFormat", "RGB")
    put(section("edid_integration"), "enabled", "false")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def atomic_write(path, data):
    tmp = path.with_name(path.name + ".usb-display.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


class VirtualDisplay:
    def __init__(self, width, height, fps, log=print):
        self.width, self.height, self.fps = width, height, fps
        self.hz = max(60, fps)
        self.log = log
        self.instance = None
        self.path = None
        self.backup = None
        self.original = None
        self.enabled = False
        self.changed = False
        self.topology = None
        self.before = None
        self.mutex = None

    def start(self):
        if not ctypes.windll.shell32.IsUserAnAdmin():
            raise RuntimeError("Run run.ps1 from an elevated PowerShell (administrator).")
        k = ctypes.windll.kernel32
        k.CreateMutexW.restype = ctypes.c_void_p
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        self.mutex = k.CreateMutexW(None, False, "Global\\USB-Display-MttVDD")
        if not self.mutex:
            raise RuntimeError("Could not create driver lifecycle mutex")
        if k.GetLastError() == 183:
            k.CloseHandle(self.mutex)
            self.mutex = None
            raise RuntimeError("Another USB-Display session is running.")
        try:
            d = find_adapter()
            if d["problem"] != 22: # CM_PROB_DISABLED
                raise RuntimeError("Dedicated MttVDD adapter must be disabled before launch; see drivers/README.md. Refusing to disrupt active displays.")
            self.instance = d["id"]
            self.before = monitors()
            if not self.before or any(m.is_vdd for m in self.before):
                raise RuntimeError("Unexpected pre-existing virtual monitor or missing interactive desktop.")
            self.topology = snapshot_topology()
            self.path = config_path()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.original = self.path.read_bytes() if self.path.exists() else None
            self.backup = self.path.with_name("vdd_settings.usb-display-backup.json")
            if self.backup.exists():
                raise RuntimeError(f"Previous session backup exists: {self.backup}; recover first (drivers/README.md).")
            import base64
            data = {"instance":self.instance,"original":None if self.original is None else base64.b64encode(self.original).decode()}
            atomic_write(self.backup, json.dumps(data).encode("utf-8"))
            self.changed = True
            atomic_write(self.path, session_config(self.original,self.width,self.height,self.hz))
            self.enabled = True
            toggle_adapter(self.instance, True)
            try:
                target = wait_virtual(self.before, 8)
            except RuntimeError:
                extend()
                target = wait_virtual(self.before, 15)
            set_mode(target.name, self.width, self.height, self.hz)
            time.sleep(.5)
            target = wait_virtual(self.before)
            if target.size != (self.width,self.height) or refresh_rate(target.name) != self.hz:
                raise RuntimeError(f"Windows did not apply requested virtual mode: {target.size}, {refresh_rate(target.name)} Hz")
            self.log(f"Extended monitor {target.name}: {self.width}x{self.height} @ {self.hz} Hz")
            return target
        except BaseException:
            self.close()
            raise

    def close(self):
        errors = []
        if self.enabled:
            try:
                toggle_adapter(self.instance, False)
                self.enabled = False
                end = time.monotonic() + 12
                while any(m.is_vdd for m in monitors()):
                    if time.monotonic() > end:
                        raise RuntimeError("Virtual monitor still present after disable")
                    time.sleep(.25)
                if self.topology:
                    restore_topology(self.topology)
            except Exception as exc:
                errors.append(str(exc))
        if self.changed and not self.enabled:
            try:
                if self.original is None:
                    self.path.unlink(missing_ok=True)
                else:
                    atomic_write(self.path, self.original)
                self.backup.unlink()
                self.changed = False
            except Exception as exc:
                errors.append(str(exc))
        if self.mutex:
            ctypes.windll.kernel32.CloseHandle(self.mutex)
            self.mutex = None
        if errors:
            self.log("Display cleanup FAILED: " + "; ".join(errors) + ". See drivers/README.md.")
        return not errors
