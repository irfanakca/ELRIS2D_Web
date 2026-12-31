<img src="elris2d_web/web/logo.svg" width="120" alt="ELRIS2D logo" align="right">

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

İndirip çift tıklayın; tarayıcıda arayüz açılır. Terminal penceresi açılmaz; programı
sağ üstteki **⏻ Kapat** düğmesiyle kapatın (yalnız sekmeyi kapatırsanız arka planda çalışmayı sürdürür,
exe'ye yeniden çift tıklayınca aynı program açılır). Hata kayıtları `ELRIS2D_Web\elris2d_web.log`
dosyasındadır (kullanıcı klasörünüzde). Exe dijital olarak imzalı olmadığından Windows SmartScreen ilk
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

İki dosya daha vardır; bunlar **ölçüm değil, yapay veridir** ve veri hazırlama penceresini denemek içindir.
Yanlarındaki `.txt` dosyaları CERES ölçüm raporu biçimindedir:

| Dosya | Bilerek bozulan |
|---|---|
| `06_YAPAY_bozuk_veri.dat` | gürültülü bir gerilim elektrodu (24), 12 sıçrama, 2 negatif değer, tutmayan 4 tekrar |
| `07_YAPAY_temas_direnci.dat` | temas direnci çok yüksek iki akım elektrodu (9 ve 20), 3 sıçrama |

```bash
elris2d-web --dir samples
```

## Özellikler

* Dizilimler: Wenner (α, β, γ), pol-pol, dipol-dipol, pol-dipol (ileri/geri),
  Wenner-Schlumberger, genel dizilim; IP, topografya, uzak elektrot
* L2 / L1 (robust) veri ve model kısıtları, sönüm takvimi, çizgi araması, quasi-Newton
* Model hücreleri: dikdörtgen bloklar, Voronoi çokgenleri ya da üçgenler
  (düzensiz yerleşim, derinlikle büyüyen hücreler; düz çözüm aynı FEM ağında)
* Ölçülen / hesaplanan yapma kesitler ve model; gerçek ölçek, duyarlılık maskesi,
  renk paletleri (ters çevrilebilir; EarthImager'ın 16 renkli skalası dahil), veri ve model için ayrı (oto/elle) renk ölçekleri,
  kesitlerin sağında dikey renk çubukları, değer etiketli kontur çizgileri
* **🔍 Veri hazırlama** (ters çözümden önce): her seviyenin (aynı a ve n) profili alt alta çizilir; şüpheli ölçüler
  gerekçesiyle listelenir (sıfır/negatif değer, komşularından sapma, çok büyük geometrik faktör, tutmayan tekrar ölçü)
  ve elektrot başına şüpheli veri oranı gösterilir. Eşikler ayarlanabilir; onaylanmayan hiçbir veri çıkarılmaz, işlemler geri alınabilir
* CERES ölçüm raporu (`.dat` ile aynı adlı `.txt`) varsa kendiliğinden bulunur: SNR, ölçü hatası, gerilim, akım ve
  akım devresi direnci (RC) denetime katılır; istenirse ters çözümde veriler ölçü hatalarına göre ağırlıklandırılır
* Veri ayıklama (tıkla/sürükle), hatalı veri çıkarma, ölçülen–hesaplanan çapraz grafiği, ayıklanmış verinin `.dat` kopyasını kaydetme, XYZ / blok / veri dışa aktarma, PNG
* Toplu ters çözüm: dosya listesinde Ctrl+tık / Shift+tık (ya da Ctrl+A) ile birden çok dosya
  seçilir, **▶ Seçilenleri çöz** hepsini aynı ayarlarla sırayla çözer ve her sonucu dosyanın yanına kaydeder
* Model sıklığı (Model sekmesi): tek çarpanla (Seyrek … En sık, 0.5–4) katman kalınlığı, blok genişliği ve
  Voronoi/üçgen hücre boyutu birlikte ayarlanır; ortaya çıkacak hücre sayısı ters çözümden önce gösterilir
* **🗺 Harita / 3B** (ayrı sayfa): paralel / dağınık hatlar `.loc` dosyalarıyla (başlangıç–bitiş ya da
  elektrot başına x y) konumlanır. Konum yoksa başlangıç noktası, azimut ve hat aralığından `.loc` üretilir.
  Hatların kayıtlı ters çözümlerinden derinlik dilimi haritaları ve 3B hacim oluşturulur.
  3B görünümde izoyüzeyler, iki özdirenç sınırı arasında kalan hacim (eşik), saydamlığı ayarlanabilen
  X/Y/derinlik kesitleri ve hacmin dış yüzeyleri (kutu) gösterilir; düşey abartma ayarlanabilir.
  Dilimlere ve 3B kesitlere ızgara ve (değerli) kontur çizgileri eklenebilir. Ölçümlerin görmediği köşe
  bölgeleri soluk gösterilir; dilimler yakınlaştırılabilir ve hareketli GIF olarak kaydedilebilir.
  PNG ve hacim CSV (x, y, derinlik, ρ) olarak dışa aktarılabilir.
  **💾 Hacmi kaydet** hacmi, hat izlerini ve görünüm ayarlarını tek bir `.elris3d` dosyasına yazar;
  **📂 Hacim aç** bunu `.dat` / `.loc` dosyaları olmadan da geri yükler
* Dosya listesi doğal sıralı (a1, a2 … a9, a10). RES2DINV veri dosyası olmayan `.dat` dosyaları
  (model çıktıları `*_modres.dat`, RES3DINV dosyaları vb.) gizlenir; sayıları listenin altında görünür
* Türkçe ve İngilizce arayüz: sağ üstteki **EN / TR** düğmesi dili değiştirir (*the interface is available in English*)
* Koyu, gri ve açık tema, klavye kısayolları

Henüz desteklenmeyenler: kuyu (borehole) verileri, ekvatoryal dipol-dipol.

## Çekirdek

| Modül | İçerik |
|---|---|
| `elris2d_web/core/datfile.py` | `.DAT` okuyucu |
| `elris2d_web/core/ceres.py` | CERES ölçüm raporu okuyucu |
| `elris2d_web/core/qc.py` | Ters çözüm öncesi veri denetimi: şüpheli ölçüler ve elektrotlar |
| `elris2d_web/core/fwd.py` | 2.5B FEM düz çözüm, karışık sınır koşulu, dalga sayısı kuadratürü, sayısal geometrik faktör, karşıtlık ilkesiyle Jacobian |
| `elris2d_web/core/fastlapack.py` | Bantlı Cholesky (LAPACK dpbtrf/dpbtrs) — ctypes ile GIL'siz, çok çekirdekli; bulunamazsa scipy'ye düşer |
| `elris2d_web/core/inversion.py` | Düzgünlük kısıtlı Gauss-Newton, L1/L2, Broyden, doğrusal IP ters çözümü |
| `elris2d_web/server.py`, `elris2d_web/web/` | Yerel web sunucusu ve arayüz |

## Test

```bash
pip install -e ".[test]"
pytest -q                 # sentetik testler, veri dosyası gerekmez
```

## Kısayollar

↑↓ dosyalar · Enter aç · Backspace üst klasör · Ctrl+F filtre · Ctrl+O klasör seç ·
Ctrl+tık / Shift+tık / Ctrl+A / Boşluk çoklu seçim ·
F5 ters çözüm · Esc durdur · P veri hazırlama · E veri ayıklama · ←→ iterasyonlar · S ayarlar · T tema ·
R renk ölçeğini ters çevir

## Geliştiren

Claude destekli olarak İrfan Akca tarafından geliştirilmiştir. Hata bildirimi ve öneriler için
[GitHub Issues](https://github.com/irfanakca/ELRIS2D_Web/issues).

## Lisans

MIT — ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.
