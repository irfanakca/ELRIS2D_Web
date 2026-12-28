# PyInstaller tarifi:  pyinstaller packaging/elris2d_web.spec   (depo kökünden)
# Çıktı: dist/ELRIS2D_Web.exe (tek dosya)
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

# programın kullanmadığı büyük modüller pakete girmesin
EXCLUDES = [
    "matplotlib", "pandas", "IPython", "jupyter", "notebook", "PIL", "pytest",
    "sympy", "numba", "llvmlite", "PyQt5", "PyQt6", "PySide2", "PySide6",
    "scipy.datasets",
    # scipy'nin array-api desteği kuruluysa bunları da çeker (exe'yi GB'larca büyütür)
    "torch", "tensorflow", "jax", "cupy", "dask", "sparse", "array_api_strict",
    "lxml", "nacl", "cryptography", "bcrypt", "win32com", "pythonwin", "tkinter.test",
]

a = Analysis(
    [os.path.join(SPECPATH, "launcher.py")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "elris2d_web", "web"), "elris2d_web/web"),
           (os.path.join(ROOT, "samples"), "samples")],      # örnek CERES verileri
    hiddenimports=[],
    excludes=EXCLUDES,
    noarchive=False,
)
pyz = PYZ(a.pure)

# --- Windows sürüm bilgisi (Özellikler → Ayrıntılar) ---
import re
from PyInstaller.utils.win32.versioninfo import (
    VSVersionInfo, FixedFileInfo, StringFileInfo, StringTable, StringStruct,
    VarFileInfo, VarStruct)

with open(os.path.join(ROOT, "elris2d_web", "__init__.py"), encoding="utf-8") as f:
    VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', f.read()).group(1)
_nums = [int(x) for x in re.findall(r"\d+", VERSION)[:4]]
_vt = tuple((_nums + [0, 0, 0, 0])[:4])

VERSION_INFO = VSVersionInfo(
    ffi=FixedFileInfo(filevers=_vt, prodvers=_vt, mask=0x3F, flags=0x0,
                      OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable("041F04B0", [       # Türkçe, Unicode
            StringStruct("CompanyName", "İrfan Akca"),
            StringStruct("FileDescription", "ELRIS2D_Web - 2B özdirenç / IP ters çözüm"),
            StringStruct("FileVersion", VERSION),
            StringStruct("InternalName", "ELRIS2D_Web"),
            StringStruct("LegalCopyright", "© İrfan Akca - MIT Lisansı"),
            StringStruct("OriginalFilename", "ELRIS2D_Web.exe"),
            StringStruct("ProductName", "ELRIS2D_Web"),
            StringStruct("ProductVersion", VERSION),
            StringStruct("Comments", "https://github.com/irfanakca/ELRIS2D_Web"),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x041F, 1200])]),
    ],
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="ELRIS2D_Web",
    console=True,          # adres ve durum bilgisi görünür; pencere kapanınca program kapanır
    upx=False,
    strip=False,
    version=VERSION_INFO,
    icon=os.path.join(SPECPATH, "elris2d.ico"),   # logo (elris2d_web/web/logo.svg) 16–256 px
)
