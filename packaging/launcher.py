"""ELRIS2D_Web.exe başlatıcısı (PyInstaller).

Çift tıklanınca yerel sunucuyu açar ve tarayıcıyı başlatır; pencere
kapatılınca program kapanır. Komut satırı seçenekleri aynen geçerlidir
(ör. ELRIS2D_Web.exe --dir D:\\Saha --port 9000).

Exe'ye gömülü örnek veriler (samples/) ilk açılışta
~/ELRIS2D_Web/ornekler klasörüne kopyalanır; gezgin ilk kez orada açılır.
Sonuç dosyaları (.elris2d.json) bu kalıcı klasöre yazılır.
"""
import os
import shutil
import sys

from elris2d_web.server import main


def _install_samples() -> str | None:
    src = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "samples")
    if not os.path.isdir(src):
        return None
    dst = os.path.join(os.path.expanduser("~"), "ELRIS2D_Web", "ornekler")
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
    samples = _install_samples()
    if "--dir" not in args:
        # çift tıklamada gezgin örnek klasöründe (yoksa kullanıcı klasöründe) açılsın
        args = ["--dir", samples or os.path.expanduser("~")] + args
    main(args)
