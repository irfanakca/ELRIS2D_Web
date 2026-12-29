"""ELRIS2D_Web.exe başlatıcısı (PyInstaller).

Çift tıklanınca yerel sunucuyu açar ve tarayıcıyı başlatır. Terminal penceresi
açılmaz: program arayüzdeki ⏻ düğmesiyle kapanır, uyarı ve hatalar
~/ELRIS2D_Web/elris2d_web.log dosyasına yazılır. Komut satırı seçenekleri aynen
geçerlidir (ör. ELRIS2D_Web.exe --dir D:\\Saha --port 9000).

Exe'ye gömülü örnek veriler (samples/) ilk açılışta
~/ELRIS2D_Web/ornekler klasörüne kopyalanır; gezgin ilk kez orada açılır.
Sonuç dosyaları (.elris2d.json) bu kalıcı klasöre yazılır.
"""
import logging
import os
import shutil
import sys
import time

HOME = os.path.join(os.path.expanduser("~"), "ELRIS2D_Web")


def _redirect_output(args) -> None:
    """Penceresiz exe'de sys.stdout / sys.stderr None'dır: çıktı log dosyasına gider.
    --help / --version terminalden çalıştırıldıysa o terminale yazılır."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    out = None
    if {"-h", "--help", "--version"} & set(args):
        try:
            import ctypes
            if ctypes.windll.kernel32.AttachConsole(-1):
                out = open("CONOUT$", "w", encoding="utf-8", buffering=1)
        except (AttributeError, OSError):
            pass
    if out is None:
        try:
            os.makedirs(HOME, exist_ok=True)
            log = os.path.join(HOME, "elris2d_web.log")
            # sona ekle: ikinci kopya, çalışan programın kayıtlarını silmesin; 1 MB'ı geçince baştan başla
            big = os.path.isfile(log) and os.path.getsize(log) > 1_000_000
            out = open(log, "w" if big else "a", encoding="utf-8", buffering=1)
            out.write(time.strftime("\n--- %Y-%m-%d %H:%M:%S\n"))
        except OSError:
            out = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = sys.stderr = out
    logging.getLogger("werkzeug").setLevel(logging.WARNING)      # her isteği değil, yalnız sorunları yaz


class _StartLock:
    """Art arda çift tıklamada ikinci kopya, birincinin sunucusu açılana kadar bekler;
    sonra onun sayfasını gösterir (iki görünmez sunucu açılmaz)."""

    def __init__(self):
        self.h = None
        try:
            import ctypes
            from ctypes import wintypes
            k = self.k = ctypes.WinDLL("kernel32")
            k.CreateSemaphoreW.restype = wintypes.HANDLE
            k.CreateSemaphoreW.argtypes = [ctypes.c_void_p, wintypes.LONG, wintypes.LONG, wintypes.LPCWSTR]
            k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k.ReleaseSemaphore.argtypes = [wintypes.HANDLE, wintypes.LONG, ctypes.c_void_p]
            h = k.CreateSemaphoreW(None, 1, 1, "Local\\ELRIS2D_Web_baslatma")
            if h and k.WaitForSingleObject(h, 30000) == 0:
                self.h = h
        except (AttributeError, OSError):
            pass

    def release(self):
        h, self.h = self.h, None
        if h:
            self.k.ReleaseSemaphore(h, 1, None)


def _progress(percent: int, text: str) -> None:
    """Açılış ekranındaki çubuk ve yazı (biçim: elris2d_web.spec içindeki BAR_TCL)."""
    try:
        import pyi_splash
        pyi_splash.update_text(f"@{percent}|{text}")
    except Exception:
        pass


def _close_splash() -> None:
    try:
        import pyi_splash              # yalnız açılış ekranlı exe'de bulunur
        pyi_splash.close()
    except Exception:
        pass


def _install_samples() -> str | None:
    src = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "samples")
    if not os.path.isdir(src):
        return None
    dst = os.path.join(HOME, "ornekler")
    try:
        os.makedirs(dst, exist_ok=True)
        for name in os.listdir(src):
            target = os.path.join(dst, name)
            if not os.path.exists(target):          # kullanıcının dosyalarına dokunma
                shutil.copy2(os.path.join(src, name), target)
        return dst
    except OSError:
        return None


if __name__ == "__main__":
    args = sys.argv[1:]
    _redirect_output(args)
    from elris2d_web.i18n import tr       # son seçilen dil (~/ELRIS2D_Web/lang.txt)
    # uzun süren yüklemeler sırayla: açılış ekranı ne yapıldığını yazar
    _progress(58, tr("Sayısal hesap kütüphanesi yükleniyor (NumPy)…"))
    import numpy  # noqa: F401
    _progress(63, tr("SciPy yükleniyor: özel fonksiyonlar…"))
    import scipy.special  # noqa: F401
    _progress(69, tr("SciPy yükleniyor: doğrusal cebir…"))
    import scipy.linalg  # noqa: F401
    import scipy.sparse.linalg  # noqa: F401
    _progress(75, tr("SciPy yükleniyor: enterpolasyon…"))
    import scipy.interpolate  # noqa: F401
    _progress(82, tr("Arayüz sunucusu yükleniyor (Flask)…"))
    import flask  # noqa: F401
    _progress(90, tr("Ters çözüm çekirdeği yükleniyor…"))
    from elris2d_web.server import main
    _progress(94, tr("Örnek veriler hazırlanıyor…"))
    samples = _install_samples()
    if "--dir" not in args:
        # çift tıklamada gezgin örnek klasöründe (yoksa kullanıcı klasöründe) açılsın
        args = ["--dir", samples or os.path.expanduser("~")] + args
    _progress(96, tr("Sunucu başlatılıyor…"))
    lock = _StartLock()

    def ready():
        lock.release()
        _close_splash()
    try:
        main(args, on_ready=ready)
    finally:
        ready()
