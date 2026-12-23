"""ELRIS2D_Web.exe başlatıcısı (PyInstaller).

Çift tıklanınca yerel sunucuyu açar ve tarayıcıyı başlatır; pencere
kapatılınca program kapanır. Komut satırı seçenekleri aynen geçerlidir
(ör. ELRIS2D_Web.exe --dir D:\\Saha --port 9000).
"""
import os
import sys

from elris2d_web.server import main

if __name__ == "__main__":
    args = sys.argv[1:]
    if "--dir" not in args:
        # çift tıklamada gezgin kullanıcının klasöründe açılsın (exe klasöründe değil)
        args = ["--dir", os.path.expanduser("~")] + args
    main(args)
