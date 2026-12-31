"""Sunucu tarafındaki metinlerin dili (tr / en).

Metinler kaynakta Türkçedir: ``tr("Klasör bulunamadı: {}", yol)``. İngilizce karşılıkları EN sözlüğündedir;
sözlükte olmayan metin Türkçe kalır. Dil, tarayıcıdan gelen her istekle ayarlanır (tek kullanıcılı yerel program).
Tarayıcıdaki metinlerin sözlüğü: web/i18n.js.
"""
from __future__ import annotations

import os
import sys

LANGS = ("tr", "en")


def _file() -> str:
    return os.path.join(os.path.expanduser("~"), "ELRIS2D_Web", "lang.txt")


def _initial() -> str:
    """Kayıtlı dil; yoksa Windows arayüz dili (Türkçe değilse İngilizce)."""
    try:
        with open(_file(), encoding="utf-8") as fh:
            v = fh.read().strip()
        if v in LANGS:
            return v
    except OSError:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            return "tr" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x1F else "en"
        except (AttributeError, OSError):
            pass
    return "tr" if (os.environ.get("LANG") or "").lower().startswith("tr") else "en"


lang = _initial()


def set_lang(v: str | None) -> None:
    global lang
    if v in LANGS:
        lang = v


def save(v: str | None) -> None:
    """Dili ~/ELRIS2D_Web klasörüne yazar (klasörü exe oluşturur; yoksa yazılmaz)."""
    set_lang(v)
    try:
        if os.path.isdir(os.path.dirname(_file())):
            with open(_file(), "w", encoding="utf-8") as fh:
                fh.write(lang)
    except OSError:
        pass


def tr(text: str, *args) -> str:
    if lang == "en":
        text = EN.get(text, text)
    return text.format(*args) if args else text


EN = {
    # exe açılış ekranı (packaging/launcher.py)
    "Sayısal hesap kütüphanesi yükleniyor (NumPy)…": "Loading the numerical library (NumPy)…",
    "SciPy yükleniyor: özel fonksiyonlar…": "Loading SciPy: special functions…",
    "SciPy yükleniyor: doğrusal cebir…": "Loading SciPy: linear algebra…",
    "SciPy yükleniyor: enterpolasyon…": "Loading SciPy: interpolation…",
    "Arayüz sunucusu yükleniyor (Flask)…": "Loading the interface server (Flask)…",
    "Ters çözüm çekirdeği yükleniyor…": "Loading the inversion core…",
    "Örnek veriler hazırlanıyor…": "Preparing the sample data…",
    "Sunucu başlatılıyor…": "Starting the server…",
    # sunucu ve çekirdek
    "Tip {}": "Type {}",
    "{} ters çözüm sürüyor": "{} inversion(s) running",
    "Çalışma klasörünü seçin": "Choose the working folder",
    "Klasör penceresi açılamadı: ": "Could not open the folder dialog: ",
    "Klasör bulunamadı: {}": "Folder not found: {}",
    "Erişim izni yok": "Access denied",
    "Okunamadı: {}": "Could not read the file: {}",
    "veri dosyası açıldıktan sonra değişmiş; dosyayı yeniden açın":
        "the data file has changed since it was opened; open it again",
    "Ayıklanmış verinin kopyasını kaydet": "Save a copy of the edited data",
    "{}_ayiklanmis{}": "{}_edited{}",
    "Veri dosyası": "Data file",
    "Kaydetme penceresi açılamadı: ": "Could not open the save dialog: ",
    "{} zaten var; adı uzantısıyla birlikte seçin":
        "{} already exists; choose the name together with its extension",
    "kaydedilemedi: {}": "could not save: {}",
    "iş yok": "no such job",
    "{} veride görünür özdirenç sıfır ya da negatif; çözülemez. Veri hazırlama penceresinden (P) çıkarın.":
        "{} data have zero or negative apparent resistivity and cannot be inverted. Remove them in the data preparation window (P).",
    "sonuç yok": "no result",
    "x\tderinlik\tozdirenc_ohmm\n": "x\tdepth\tresistivity_ohmm\n",
    "hucre,merkez_x,merkez_z,ozdirenc_ohmm,duyarlilik,koseler_x_z\n":
        "cell,centre_x,centre_z,resistivity_ohmm,sensitivity,vertices_x_z\n",
    "{}_hucreler_it{}.csv": "{}_cells_it{}.csv",
    "x_sol,x_sag,z_ust,z_alt,ozdirenc_ohmm,duyarlilik\n":
        "x_left,x_right,z_top,z_bottom,resistivity_ohmm,sensitivity\n",
    "{}_bloklar_it{}.csv": "{}_blocks_it{}.csv",
    "A,B,M,N,x_orta,derinlik,olculen,hesaplanan,fark_yuzde\n":
        "A,B,M,N,x_mid,depth,measured,calculated,misfit_percent\n",
    "{}_veri_it{}.csv": "{}_data_it{}.csv",
    "bilinmeyen format": "unknown format",
    "_veri.csv": "_data.csv",
    "okunamadı: {}": "could not read: {}",
    "kayıtlı ters çözüm sonucu yok": "no saved inversion result",
    "başlangıç, azimut ve hat aralığı sayı olmalı":
        "the start point, azimuth and line spacing must be numbers",
    "kullanılabilir hat yok (her hat için .loc ve kayıtlı ters çözüm gerekli)":
        "no usable line (every line needs a .loc file and a saved inversion)",
    "Hacmi kaydet": "Save volume",
    "hacim bulunamadı; yeniden oluşturun": "volume not found; build it again",
    "eşik sınırları sayı olmalı": "the threshold limits must be numbers",
    "Hacim aç": "Open volume",
    "Dosya penceresi açılamadı: ": "Could not open the file dialog: ",
    "hacim bulunamadı": "volume not found",
    "x_dogu,y_kuzey,derinlik,ozdirenc_ohmm\n": "x_east,y_north,depth,resistivity_ohmm\n",
    "attachment; filename=elris2d_hacim.csv": "attachment; filename=elris2d_volume.csv",
    "Port {} başka bir program tarafından kullanılıyor; --port ile başka bir port seçin.":
        "Port {} is used by another program; choose another one with --port.",
    "ELRIS2D_Web – 2B özdirenç/IP ters çözüm arayüzü":
        "ELRIS2D_Web – 2D resistivity / IP inversion interface",
    "sunucu portu (8765)": "server port (8765)",
    "dosya gezgininin ilk açılacağı klasör": "folder in which the file explorer opens",
    "tarayıcıyı otomatik açma": "do not open the browser",
    "ELRIS2D_Web zaten çalışıyor: {}": "ELRIS2D_Web is already running: {}",
    "ELRIS2D_Web {} arayüzü: {}   (kapatmak için Ctrl+C)":
        "ELRIS2D_Web {} interface: {}   (Ctrl+C to stop)",
    "hücre tipi {!r} desteklenmiyor": "cell type {!r} is not supported",
    "Desteklenmeyen dizilim tipi: {}": "Unsupported array type: {}",
    "Beklenmeyen dosya sonu": "Unexpected end of file",
    "Kuyu (borehole) verileri henüz desteklenmiyor.": "Borehole data are not supported yet.",
    "Ekvatoryal dipol-dipol (3B geometri) henüz desteklenmiyor.":
        "The equatorial dipole-dipole array (3D geometry) is not supported yet.",
    "Satır {}: elektrot sayısı {}": "Line {}: number of electrodes is {}",
    "Topografya tipi 1 (eğim boyunca mesafe) yaklaşık olarak işlendi.":
        "Topography type 1 (distance along the slope) was handled approximately.",
    "Veriler direnç (Ohm) olarak verilmiş; geometrik faktörle görünür özdirence çevrilecek.":
        "The data are resistances (Ohm); they are converted to apparent resistivity with the geometric factor.",
    "çıkarılan veriler dosyayla uyuşmuyor": "the removed data do not match the file",
    "bütün veriler çıkarılmış": "all data have been removed",
    "özgün veri dosyasının üzerine yazılmaz; başka bir ad seçin":
        "the original data file is not overwritten; choose another name",
    "Cholesky başarısız (info={})": "Cholesky factorization failed (info={})",
    "Cholesky başarısız (info={}); model değerlerini kontrol edin.":
        "Cholesky factorization failed (info={}); check the model values.",
    "Bantlı çözüm başarısız": "The banded solution failed",
    "Önce homojen referans hesaplanmalı (calibrate).":
        "The homogeneous reference must be computed first (calibrate).",
    "{}: en az iki koordinat satırı gerekli ({} bulundu)":
        "{}: at least two coordinate lines are needed ({} found)",
    "{}: hattın başı ve sonu aynı nokta": "{}: the line starts and ends at the same point",
    "hacim için en az bir hat gerekli": "at least one line is needed for a volume",
    "biçim adı farklı": "different format name",
    "dizi boyutları uyuşmuyor": "array sizes do not match",
    "{} geçerli bir ELRIS2D_Web hacim dosyası değil ({})":
        "{} is not a valid ELRIS2D_Web volume file ({})",
    "hacim": "volume",
    "ELRIS2D hacim dosyası": "ELRIS2D volume file",
    "Tüm dosyalar": "All files",
    "ELRIS2D_Web: başlangıç ({:g}, {:g}), azimut {:g}°, hat {}, aralık {:g} m ({})":
        "ELRIS2D_Web: start ({:g}, {:g}), azimuth {:g}°, line {}, spacing {:g} m ({})",
    "sağ": "right",
    "sol": "left",
    "Uzak elektrot(lar) sonsuzda kabul edildi (dosyada tam geometrik faktör kullanılmış; uzak elektrot yakınsa küçük sapma olabilir).":
        "The remote electrode(s) are taken at infinity (the file uses the full geometric factor; small deviations are possible if the remote electrode is close).",
    "Uzak elektrot(lar) sonsuzda kabul edildi.": "The remote electrode(s) are taken at infinity.",
    "Pol-pol": "Pole-pole",
    "Dipol-dipol": "Dipole-dipole",
    "Pol-dipol": "Pole-dipole",
    "Ekvatoryal dipol-dipol": "Equatorial dipole-dipole",
    "Genel dizilim": "General array",
    "Kuyu (genel)": "Borehole (general)",
    "Kuyu": "Borehole",
}
