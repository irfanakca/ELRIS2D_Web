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
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="ELRIS2D_Web",
    console=True,          # adres ve durum bilgisi görünür; pencere kapanınca program kapanır
    upx=False,
    strip=False,
)
