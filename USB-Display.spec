# -*- mode: python ; coding: utf-8 -*-
"""Windows x64 one-directory bundle; build on Windows with build.ps1."""
from pathlib import Path
from importlib.metadata import distribution
from PyInstaller.utils.hooks import collect_all, collect_delvewheel_libs_directory

root=Path(SPECPATH)
datas=[(str(root/"index.html"),"."),(str(root/"usb-display.ico"),".")]
binaries=[]
hiddenimports=["cv2","numpy","win32api","win32con","pywintypes","_cffi_backend",
               "soundcard.mediafoundation"]
# The installed wheel and our source module both use the name windows_capture.
# Bundle the wheel's real Python + native files under a distinct vendor path
# and explicitly load that package through the existing private alias.
dist=distribution("windows-capture")
wheel=Path(dist.locate_file("windows_capture/__init__.py")).parent
if not (wheel/"__init__.py").is_file():
    raise RuntimeError("The windows-capture wheel is missing")
native_count=0
for path in wheel.rglob("*"):
    if not path.is_file() or "__pycache__" in path.parts or path.suffix==".pyc":
        continue
    destination=str(Path("vendor/wgc")/path.parent.relative_to(wheel))
    if path.suffix.lower() in (".dll",".pyd"):
        binaries.append((str(path),destination))
        native_count+=1
    else:
        datas.append((str(path),destination))
if not native_count:
    raise RuntimeError("No native Windows Graphics Capture extension found")
# PyAV contains dynamically imported codec modules and FFmpeg DLLs.
# SoundCard needs its CFFI header data at runtime.
for package in ("av","soundcard"):
    d,b,h=collect_all(package)
    datas+=d;binaries+=b;hiddenimports+=h
datas,binaries=collect_delvewheel_libs_directory("av",datas=datas,binaries=binaries)
# The PyInstaller OpenCV, NumPy, Tkinter and pywin32 hooks handle their own
# dynamic dependencies. cv2 is explicit because WGC is loaded from disk.
a=Analysis([str(root/"desktop.py")],pathex=[str(root)],binaries=binaries,datas=datas,
           hiddenimports=hiddenimports,hookspath=[],runtime_hooks=[],excludes=["pytest"],
           noarchive=False)
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name="USB-Display",
        debug=False,bootloader_ignore_signals=False,strip=False,upx=False,
        console=False,icon=str(root/"usb-display.ico"),uac_admin=True,
        disable_windowed_traceback=False)
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name="USB-Display")
