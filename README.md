# ELRIS2D_Web — 2B özdirenç / IP ters çözüm

Elektrik özdirenç tomografisi (ERT) ve IP (yüklenebilirlik) verileri için 2B ters
çözüm programı. `.DAT` metin biçimindeki ölçüm dosyalarını okur; yayımlanmış
yöntemlerle (deGroot-Hedlin & Constable 1990, Loke & Barker 1996,
Dey & Morrison 1979) sıfırdan yazılmıştır. Arayüz tarayıcıda çalışır; hesaplar
yerel bilgisayarda yapılır, veri hiçbir yere gönderilmez.

*English: 2D electrical resistivity / IP inversion (smoothness-constrained
Gauss-Newton, 2.5D finite-element forward model) with a local browser UI.*

## Kurulum

**Windows – hazır program (Python gerekmez)**

[**ELRIS2D_Web.exe indir**](https://github.com/irfanakca/ELRIS2D_Web/releases/latest/download/ELRIS2D_Web.exe)
(tek dosya, ~50 MB · [tüm sürümler](https://github.com/irfanakca/ELRIS2D_Web/releases))

İndirip çift tıklayın; tarayıcıda arayüz açılır. Açılan konsol penceresi kapanınca
program da kapanır. Exe dijital olarak imzalı olmadığından Windows SmartScreen ilk
açılışta uyarı verebilir: *Ek bilgi → Yine de çalıştır*.

**pip**

```bash
pip install elris2d-web       # PyPI'de yayımlandıktan sonra
# ya da doğrudan GitHub'dan:
pip install git+https://github.com/irfanakca/ELRIS2D_Web.git
```

**conda**

```bash
conda install -c conda-forge elris2d-web   # conda-forge'a kabul edildikten sonra
# ya da kaynaktan:
conda env create -f environment.yml && conda activate elris2d-web
```

Gereken paketler: Python ≥ 3.10, numpy, scipy, flask (ve "Gözat" penceresi için tkinter).

## Çalıştırma

```bash
elris2d-web                         # tarayıcıda http://127.0.0.1:8765 açılır
elris2d-web --dir D:\Saha\2026      # gezgin bu klasörde açılsın
elris2d-web --port 9000 --no-browser
python -m elris2d_web               # kurulum yapmadan, kaynak klasörden
```

Windows'ta kaynak klasördeki `ELRIS2D_Web.bat` dosyasına çift tıklamak da yeterlidir.

## Örnek veriler

`samples/` klasöründe CERES cihazıyla toplanmış beş gerçek saha ölçümü vardır
(genel dizilim .DAT biçimi). Depoyla birlikte iner; exe ise bunları ilk açılışta
`%USERPROFILE%\ELRIS2D_Web\ornekler` klasörüne kopyalar ve gezgini orada açar.

| Dosya | Elektrot | Veri | Aralık (m) | Varsayılan ayarlarla RMS |
|---|---|---|---|---|
| `01_ANTALYA_0134.dat` | 136 | 1000 | 10 | 37,6 → 4,4 % |
| `02_ERT_0174.dat` | 40 | 155 | 5 | 37,8 → 4,8 % |
| `03_ISPARTA_0003.dat` | 48 | 357 | 5 | 58,8 → 3,0 % |
| `04_BOLU_002.dat` | 64 | 651 | 10 | 25,6 → 5,5 % |
| `05_ERT_0155_ANKARA.dat` | 48 | 304 | 1 | 26,4 → 2,1 % |

```bash
elris2d-web --dir samples
```

## Özellikler

* Dizilimler: Wenner (α, β, γ), pol-pol, dipol-dipol, pol-dipol (ileri/geri),
  Wenner-Schlumberger, genel dizilim; IP, topografya, uzak elektrot
* L2 / L1 (robust) veri ve model kısıtları, sönüm takvimi, çizgi araması, quasi-Newton
* Model hücreleri: dikdörtgen bloklar, Voronoi çokgenleri ya da üçgenler
  (düzensiz yerleşim, derinlikle büyüyen hücreler; ileri çözüm aynı FEM ağında)
* Ölçülen / hesaplanan yapma kesitler ve model; gerçek ölçek, duyarlılık maskesi,
  renk paletleri (ters çevrilebilir), veri ve model için ayrı (oto/elle) renk ölçekleri,
  kesitlerin sağında dikey renk çubukları, değer etiketli kontur çizgileri
* Veri ayıklama (tıkla/sürükle), hatalı veri çıkarma, XYZ / blok / veri dışa aktarma, PNG
* Toplu ters çözüm: dosya listesinde Ctrl+tık / Shift+tık (ya da Ctrl+A) ile birden çok dosya
  seçilir, **▶ Seçilenleri çöz** hepsini aynı ayarlarla sırayla çözer ve her sonucu dosyanın yanına kaydeder
* Açık / koyu tema, klavye kısayolları

Henüz desteklenmeyenler: kuyu (borehole) verileri, ekvatoryal dipol-dipol.

## Çekirdek

| Modül | İçerik |
|---|---|
| `elris2d_web/core/datfile.py` | `.DAT` okuyucu |
| `elris2d_web/core/fwd.py` | 2.5B FEM ileri çözüm, karışık sınır koşulu, dalga sayısı kuadratürü, sayısal geometrik faktör, karşıtlık ilkesiyle Jacobian |
| `elris2d_web/core/fastlapack.py` | Bantlı Cholesky (LAPACK dpbtrf/dpbtrs) — ctypes ile GIL'siz, çok çekirdekli; bulunamazsa scipy'ye düşer |
| `elris2d_web/core/inversion.py` | Düzgünlük kısıtlı Gauss-Newton, L1/L2, Broyden, doğrusal IP ters çözümü |
| `elris2d_web/core/smart.py` | (Deneysel) Akıllı ölçüm: ölçüm sırasında okumaları tahmin edip hatalı okumaları yakalar |
| `elris2d_web/server.py`, `elris2d_web/web/` | Yerel web sunucusu ve arayüz |

## Akıllı ölçüm (deneysel)

`core/smart.py`, ölçüm cihazına bağlanacak bir kalite kontrol döngüsüdür. Her okumadan
önce değeri tahmin eder; okuma tahminden gürbüz (MAD) bir eşikten fazla saparsa ölçümü
tekrarlatır:

1. **Fiziksel tahmin** — o ana kadar kabul edilen ölçümlere birkaç adım Gauss-Newton ile
   uyan modelin FEM ileri çözümü (ilk ölçümlerde homojen yarı-uzay).
2. **Komşu düzeltmesi** — aynı derinlik seviyesindeki en yakın kabul edilmiş ölçümün tahmin
   hatası eklenir (model hatası uzayda süreklidir; seviye geçişlerini düzeltir).
3. **ML düzeltmesi** — kalan hatayı geometriden öğrenen küçük bir MLP (saf NumPy);
   yalnızca ayrılmış doğrulama verisinde tahmini en az %10 iyileştiriyorsa kullanılır.
4. **Karar** — iki okuma birbirini tutunca durulur. Tutan okumalar tahminden hâlâ uzaksa
   değer gerçek yapıdır ve **olduğu gibi kabul edilir** (modele doğru düzeltilmez); hiçbiri
   tutmazsa ortanca alınır ve ölçüm `unstable` işaretlenir. Kontak direnci sınırı aşan
   elektrotları kullanan ölçümler `contact` olarak işaretlenir.

```python
from elris2d_web.core.datfile import read_dat
from elris2d_web.core.smart import SmartAcquisition, simulated_device

s = read_dat("samples/02_ERT_0174.dat")
cihaz = simulated_device(s.rho, noise=0.01, outlier_rate=0.05)   # gerçek cihazda: measure(i) -> Ohm.m
sonuc = SmartAcquisition(s, cihaz, contact={0.0: 850.0}).run()  # contact: {elektrot x: Ohm}
print(sonuc.summary())
```

Örnek verilerde benzetim (%1 gürültü, ölçümlerin %5'inin ilk okumasına ×2–×5 sıçrama):

| Dosya | Veri | Yakalanan sıçrama | Temiz veride tekrar | Ortanca tahmin hatası |
|---|---|---|---|---|
| `01_ANTALYA_0134.dat` | 1000 | 45 / 46 | 6,7 % | %7 |
| `02_ERT_0174.dat` | 155 | 4 / 4 | 2,8 % | %7 |
| `03_ISPARTA_0003.dat` | 357 | 17 / 17 | 12,4 % | %4 |
| `04_BOLU_002.dat` | 651 | 28 / 28 | 4,1 % | %7 |
| `05_ERT_0155_ANKARA.dat` | 304 | 15 / 15 | 9,3 % | %5 |

("Temiz" değerler saha ölçümlerinin kendisidir; içlerindeki gerçek hatalı okumalar da
tekrar oranına girer.) Gerçek cihaz bağlantısı ve arayüz entegrasyonu henüz yoktur.

## Test

```bash
pip install -e ".[test]"
pytest -q                 # sentetik testler, veri dosyası gerekmez
```

## Kısayollar

↑↓ dosyalar · Enter aç · Backspace üst klasör · Ctrl+F filtre · Ctrl+O klasör seç ·
Ctrl+tık / Shift+tık / Ctrl+A / Boşluk çoklu seçim ·
F5 ters çözüm · Esc durdur · E veri ayıklama · ←→ iterasyonlar · S ayarlar · T tema ·
R renk ölçeğini ters çevir

## Lisans

MIT — ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.
