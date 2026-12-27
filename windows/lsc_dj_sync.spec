# PyInstaller: puts Python, the packages and the program together in dist/LSC DJ Sync/ (LSC DJ Sync.exe).
# Run it on Windows from the main folder:  pyinstaller --noconfirm windows/lsc_dj_sync.spec
import os
import re

from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo,
                                                 VarStruct, VSVersionInfo)

NAME = "LSC DJ Sync"
ROOT = os.path.dirname(SPECPATH)
with open(os.path.join(ROOT, "lscdj", "__init__.py"), encoding="utf-8") as f:
    VERSION = re.search(r'__version__ = "([\d.]+)"', f.read()).group(1)
numbers = tuple(int(n) for n in (VERSION.split(".") + ["0"] * 4)[:4])

# Windows shows this in the properties of the .exe, in the Task Manager and in the firewall question
version = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[StringFileInfo([StringTable("040904B0", [StringStruct("FileDescription", NAME),
                                                   StringStruct("FileVersion", VERSION),
                                                   StringStruct("InternalName", NAME),
                                                   StringStruct("OriginalFilename", NAME + ".exe"),
                                                   StringStruct("ProductName", NAME),
                                                   StringStruct("ProductVersion", VERSION)])]),
          VarFileInfo([VarStruct("Translation", [0x0409, 1200])])])

a = Analysis(
    [os.path.join(SPECPATH, "program.py")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "lscdj", "web"), "lscdj/web")] + collect_data_files("soundcard"),
    hiddenimports=["_cffi_backend", "soundcard.mediafoundation", "qrcode.image.svg", "webview.platforms.winforms",
                   "webview.platforms.edgechromium"],
    excludes=["tkinter", "pytest", "numpy.f2py", "numpy.testing", "PIL", "IPython"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name=NAME, console=False, upx=False, version=version,
          icon=os.path.join(ROOT, "lscdj", "web", "icon.ico"))
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name=NAME)
