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
    _init = f.read()
VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', _init).group(1)
DATE = ".".join(reversed(re.search(r'__date__\s*=\s*"([^"]+)"', _init).group(1).split("-")))   # gg.aa.yyyy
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

# açılış ekranı: exe açılırken görünür, tarayıcı açılınca launcher.py kapatır
# İlerleme çubuğu: açılan her dosyada PyInstaller status_text'i dosya adıyla günceller (%0–%55, sayarak);
# sonra launcher.py "@yüzde|ileti" gönderir. PyInstaller'ın ekran betiğine (Tcl) eklenir.
BAR_TCL = r"""
set elris_n 0
set elris_total %d
.root.canvas create rectangle 60 214 380 222 -fill #2c3340 -outline ""
.root.canvas create rectangle 60 214 60 222 -fill #3d8bfd -outline "" -tag elris_bar
.root.canvas create text 220 242 -fill #9aa4b5 -font {{Segoe UI} -13} -tag elris_txt -text "Ba\u015flat\u0131l\u0131yor\u2026"
.root.canvas create text 220 174 -fill #d8dde6 -font {{Segoe UI} -13} -text "%s"
.root.canvas create text 220 194 -fill #9aa4b5 -font {{Segoe UI} -13} -text "%s"
proc elris_update {args} {
    global status_text elris_n elris_total
    if {[regexp {^@([0-9]+)\|(.*)$} $status_text -> p m]} {
        .root.canvas itemconfigure elris_txt -text $m
    } else {
        incr elris_n
        if {$elris_n > $elris_total} { set elris_n $elris_total }
        set p [expr {55.0 * $elris_n / $elris_total}]
        .root.canvas itemconfigure elris_txt -text "Program dosyalar\u0131 a\u00e7\u0131l\u0131yor\u2026 ($elris_n / $elris_total)"
    }
    .root.canvas coords elris_bar 60 214 [expr {60 + 3.2 * $p}] 222
}
set status_text ""
trace add variable status_text write elris_update
"""


def _tcl(t):                       # ASCII dışı harfler Tcl kaçışıyla
    return "".join(c if ord(c) < 128 else "\\u%04x" % ord(c) for c in t)


class ProgressSplash(Splash):
    def generate_script(self):
        script = super().generate_script() + BAR_TCL % (
            len(a.binaries) + len(a.datas),
            _tcl(f"Sürüm {VERSION}  ·  Son güncelleme: {DATE}"), _tcl("İrfan Akca"))
        with open(self.script_name, "w", encoding="utf-8") as f:
            f.write(script)
        return script


splash = ProgressSplash(os.path.join(SPECPATH, "splash.png"), binaries=a.binaries, datas=a.datas,
                text_pos=None, always_on_top=False)

exe = EXE(
    pyz,
    a.scripts,
    splash,
    splash.binaries,
    a.binaries,
    a.datas,
    name="ELRIS2D_Web",
    console=False,         # terminal penceresi açılmaz; program arayüzdeki ⏻ düğmesiyle kapanır
    upx=False,
    strip=False,
    version=VERSION_INFO,
    icon=os.path.join(SPECPATH, "elris2d.ico"),   # E2D simgesi, 16–256 px (küçük boyutlar sade çizim)
)
