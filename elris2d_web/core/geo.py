"""Hat konumları (.loc), derinlik dilimleri ve 3B hacim / izoyüzey.

``.loc`` dosyası her ``.dat`` dosyasının yanında, aynı adla durur. Kabul edilen biçimler
(boş satırlar ve ``#`` yorumları atlanır; her satırdaki *son iki sayı* (x, y) alınır,
böylece baştaki sıra numarası koordinat sanılmaz):

* iki satır: hattın başı ve sonu (doğu, kuzey; metre)::

      # Hat 3
      412340.5   4041880.2
      412370.5   4041862.7

* elektrot başına bir satır (``sıra  x  y``). Satır sayısı elektrot sayısına eşitse
  hat kıvrımlı olabilir: konumlar elektrotlar arasında doğrusal enterpolasyonla bulunur;
  eşit değilse yalnız ilk ve son satır kullanılır (düz hat).

``kuzey doğu`` sırası otomatik algılanır (birinci değer >= 1e6 ve ikinci < 1e6 ise yer
değiştirilir: projeksiyon doğusu 1 000 000 m'ye ulaşmaz, kuzeyi çoğunlukla aşar).

Derinlik dilimleri: her hattın kayıtlı ters çözüm modeli düzenli bir x–derinlik
ızgarasına alınır, x ekseni ``.loc`` ile (doğu, kuzey)'ye taşınır, tüm hatlar ortak bir
derinlik eksenine örneklenir ve her derinlikte noktalar log10(ρ) uzayında doğrusal
olarak (dışbükey örtü dışına taşmadan) ortak bir (x, y) ızgarasına enterpole edilir.
Hatlardan uzak alanlar (hat bantlarının dışı) boş bırakılır: ayrı hatlar arasındaki
boşluk düzgün bir yüzeyle "köprülenmez".

İzoyüzey: düzenli hacimde marching tetrahedra (her küp 6 dörtyüzlüye bölünür); yalnız
numpy ile, vektörel.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

import numpy as np
from ..i18n import tr

_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


# ---------------------------------------------------------------- .loc
@dataclass
class LineLocation:
    points: np.ndarray                 # (k, 2) doğu, kuzey (k >= 2)
    path: str = ""

    @property
    def start(self) -> np.ndarray:
        return self.points[0]

    @property
    def end(self) -> np.ndarray:
        return self.points[-1]

    @property
    def length(self) -> float:
        return float(np.sum(np.linalg.norm(np.diff(self.points, axis=0), axis=1)))

    @property
    def azimuth(self) -> float:
        """Başlangıçtan sona pusula açısı (0 = kuzey, 90 = doğu, saat yönünde)."""
        d = self.end - self.start
        return float(np.degrees(np.arctan2(d[0], d[1])) % 360.0)

    def positions(self, x_local: np.ndarray, electrodes: np.ndarray) -> np.ndarray:
        """Hat boyu x değerlerini (dat dosyasındaki elektrot x'leriyle aynı ölçekte)
        (doğu, kuzey)'ye taşır. ``electrodes``: hattın elektrot x'leri (artan)."""
        x = np.asarray(x_local, float)
        el = np.sort(np.asarray(electrodes, float))
        P = self.points
        if len(P) == len(el) and len(P) > 2:          # elektrot başına konum: kıvrımlı hat
            return np.column_stack([np.interp(x, el, P[:, 0]), np.interp(x, el, P[:, 1])])
        span = el[-1] - el[0]
        t = np.zeros_like(x) if span == 0 else (x - el[0]) / span
        return P[0][None, :] + t[:, None] * (P[-1] - P[0])[None, :]


def _en_order(xy: np.ndarray) -> np.ndarray:
    if xy[0] >= 1.0e6 and abs(xy[1]) < 1.0e6:
        return xy[::-1].copy()
    return xy


def read_loc(path: str) -> LineLocation:
    rows = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            nums = [float(m) for m in _NUM.findall(line.replace(",", " "))]
            if len(nums) >= 2:
                rows.append(_en_order(np.array(nums[-2:])))
    if len(rows) < 2:
        raise ValueError(tr("{}: en az iki koordinat satırı gerekli ({} bulundu)", os.path.basename(path), len(rows)))
    P = np.array(rows, float)
    if np.allclose(P[0], P[-1]):
        raise ValueError(tr("{}: hattın başı ve sonu aynı nokta", os.path.basename(path)))
    return LineLocation(P, path)


def loc_path_for(dat_path: str) -> str:
    return os.path.splitext(dat_path)[0] + ".loc"


def direction_vectors(azimuth_deg: float, side: str = "right"):
    """(hat yönü, dik yön) birim vektörleri. ``azimuth_deg`` pusula açısı
    (0 = kuzey/+y, 90 = doğu/+x); ``side`` ilerleme yönüne göre "right" / "left"."""
    az = np.radians(azimuth_deg)
    along = np.array([np.sin(az), np.cos(az)])
    right = np.array([along[1], -along[0]])
    return along, (right if side == "right" else -right)


def generate_positions(electrodes, *, origin, azimuth_deg, line_index=0, line_spacing=0.0,
                       side="right") -> np.ndarray:
    """Bir hattın elektrot konumları (n, 2). İlk elektrot ``origin``'den
    ``line_index × line_spacing`` kadar dik yönde kaydırılmış noktadadır; elektrotlar
    dat dosyasındaki gerçek x aralıklarıyla ``azimuth_deg`` yönünde dizilir."""
    el = np.sort(np.asarray(electrodes, float))
    along, perp = direction_vectors(azimuth_deg, side)
    start = np.asarray(origin, float) + line_index * line_spacing * perp
    return start[None, :] + (el - el[0])[:, None] * along[None, :]


def write_loc(path: str, positions: np.ndarray, comment: str = "") -> None:
    lines = [f"# {comment}"] if comment else []
    lines += [f"{i + 1}\t{x:.4f}\t{y:.4f}" for i, (x, y) in enumerate(positions)]
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")


# ---------------------------------------------------------------- hacim
@dataclass
class LineGrid:
    name: str
    xy: np.ndarray            # (nx, 2) doğu, kuzey
    depth: np.ndarray         # (nz,) artan, >= 0
    log10: np.ndarray         # (nz, nx)
    trace: np.ndarray         # (k, 2) hattın izi (elektrot konumları ya da baş-son)
    rms: float | None = None
    margin: np.ndarray | None = None   # (nz, nx) veri kapsamının kenarına uzaklık (m); eksi: kapsam dışı


@dataclass
class Volume:
    x: np.ndarray             # (nx,) doğu, artan
    y: np.ndarray             # (ny,) kuzey, artan
    z: np.ndarray             # (nz,) derinlik, artan
    log10: np.ndarray         # (nz, ny, nx), hat bantları dışında NaN
    traces: list = field(default_factory=list)   # [(ad, (k,2))]
    halfwidth: float = 0.0
    margin: np.ndarray | None = None   # (nz, ny, nx) LineGrid.margin'in hacme taşınmışı


def coverage_margin(gx, gz, x, depth, x0, x1, zb, widen=0.7):
    """Bir hattın x–derinlik ızgarasında veri kapsamının eğik kenarına yatay uzaklık (m), eksi değer
    ölçümlerin görmediği alt köşelerdir. Kenarlar model kesitinin alt köşe kırpmasıyla aynıdır
    (``modelSides``, app.js): veri noktalarının (x, araştırma derinliği) örtüsünden biraz geniş."""
    x, depth = np.asarray(x, float), np.asarray(depth, float)
    ok = np.isfinite(x) & np.isfinite(depth) & (depth > 0)
    sL = sR = 0.0
    if ok.any():
        sL = widen * max(0.0, float(np.min((x[ok] - x0) / depth[ok])))
        sR = widen * max(0.0, float(np.min((x1 - x[ok]) / depth[ok])))
    room, need = 0.8 * (x1 - x0), (sL + sR) * zb
    if need > room:                       # tabanda açıklığın en az %20'si kalsın
        sL, sR = sL * room / need, sR * room / need
    X, Z = np.meshgrid(np.asarray(gx, float), np.asarray(gz, float))
    return np.minimum(X - (x0 + sL * Z), (x1 - sR * Z) - X)


def _segments(traces):
    segs = []
    for name, P in traces:
        P = np.asarray(P, float)
        for i in range(len(P) - 1):
            segs.append((name, P[i], P[i + 1]))
    return segs


def _dist_to_trace(Q: np.ndarray, P: np.ndarray) -> np.ndarray:
    """Q (m, 2) noktalarının P çoklu doğrusuna (k, 2) uzaklığı; uç noktalarda
    yarım daire yerine kesik bant (hat sonlarından dışarı taşmaz) için ayrıca
    izdüşüm parametresi döndürülür."""
    best = np.full(len(Q), np.inf)
    for i in range(len(P) - 1):
        a, b = P[i], P[i + 1]
        ab = b - a
        L2 = float(ab @ ab) or 1e-12
        t = ((Q - a) @ ab) / L2
        tc = np.clip(t, 0.0, 1.0)
        d = np.linalg.norm(Q - (a + tc[:, None] * ab), axis=1)
        # hat uçlarının ötesine geçen noktalar bandın dışında
        if i == 0:
            d = np.where(t < -1e-9, np.inf, d)
        if i == len(P) - 2:
            d = np.where(t > 1 + 1e-9, np.inf, d)
        best = np.minimum(best, d)
    return best


def auto_halfwidth(traces) -> float:
    """Bant yarı genişliği: hatların birbirine en yakın uzaklıklarının ortancasının
    yarısı (komşu bantlar birleşir, boşluk kalmaz); tek hatta hat boyunun %5'i."""
    if len(traces) < 2:
        P = np.asarray(traces[0][1], float)
        return max(0.05 * float(np.sum(np.linalg.norm(np.diff(P, axis=0), axis=1))), 0.5)
    near = []
    for i, (_, P) in enumerate(traces):
        P = np.asarray(P, float)
        mid = P[len(P) // 2] if len(P) > 2 else 0.5 * (P[0] + P[-1])
        ds = []
        for j, (_, Q) in enumerate(traces):
            if i == j:
                continue
            Q = np.asarray(Q, float)
            # orta noktanın diğer hatta uzaklığı (uç kesmesi olmadan)
            best = np.inf
            for k in range(len(Q) - 1):
                a, b = Q[k], Q[k + 1]
                ab = b - a
                t = np.clip(((mid - a) @ ab) / (float(ab @ ab) or 1e-12), 0, 1)
                best = min(best, float(np.linalg.norm(mid - (a + t * ab))))
            ds.append(best)
        near.append(min(ds))
    return max(0.55 * float(np.median(near)), 0.25)


def build_volume(lines: list[LineGrid], *, depths=None, n_levels=20, step=None,
                 halfwidth=None, max_cells=200 * 200) -> Volume:
    from scipy.interpolate import griddata
    if not lines:
        raise ValueError(tr("hacim için en az bir hat gerekli"))
    zmax = min(float(l.depth[-1]) for l in lines) if len(lines) > 1 else float(lines[0].depth[-1])
    if depths is None:
        depths = np.linspace(zmax / n_levels, zmax, n_levels)
    depths = np.asarray(depths, float)
    traces = [(l.name, l.trace) for l in lines]
    hw = float(halfwidth) if halfwidth else auto_halfwidth(traces)

    allxy = np.vstack([l.xy for l in lines])
    e0, n0 = allxy.min(0) - hw
    e1, n1 = allxy.max(0) + hw
    if not step:
        # hat üzerindeki örnek aralığıyla uyumlu, toplam hücre sınırlı
        dx = float(np.median([np.median(np.linalg.norm(np.diff(l.xy, axis=0), axis=1)) for l in lines]))
        step = max(dx, np.sqrt((e1 - e0) * (n1 - n0) / max_cells))
    step = float(step)
    gx = np.arange(e0, e1 + 0.5 * step, step)
    gy = np.arange(n0, n1 + 0.5 * step, step)
    X, Y = np.meshgrid(gx, gy)
    Q = np.column_stack([X.ravel(), Y.ravel()])

    inside = np.zeros(len(Q), bool)
    for _, P in traces:
        inside |= _dist_to_trace(Q, np.asarray(P, float)) <= hw

    # her hat: derinlik sütunlarını ortak derinlik eksenine örnekle
    def sample(l, A):
        R = np.full((len(depths), len(l.xy)), np.nan)
        for i in range(len(l.xy)):
            R[:, i] = np.interp(depths, l.depth, A[:, i], left=np.nan, right=np.nan)
        return R
    cols = [sample(l, l.log10) for l in lines]
    has_m = all(l.margin is not None for l in lines)
    mcols = [sample(l, l.margin) for l in lines] if has_m else cols
    pts = np.vstack([l.xy for l in lines])
    vol = np.full((len(depths), len(gy), len(gx)), np.nan)
    mar = np.full_like(vol, np.nan) if has_m else None
    single = len(lines) == 1 or np.linalg.matrix_rank(pts - pts.mean(0), tol=1e-6) < 2
    for k in range(len(depths)):
        v = np.column_stack([np.concatenate([c[k] for c in cols]), np.concatenate([c[k] for c in mcols])])
        ok = np.isfinite(v).all(1)
        if ok.sum() < 3:
            continue
        if single:
            G = griddata(pts[ok], v[ok], Q, method="nearest")
        else:
            G = griddata(pts[ok], v[ok], Q, method="linear")
            # dışbükey örtü kenarındaki ince boşlukları (bant içinde) en yakınla doldur
            miss = inside & ~np.isfinite(G[:, 0])
            if miss.any():
                G[miss] = griddata(pts[ok], v[ok], Q[miss], method="nearest")
        G[~inside] = np.nan
        vol[k] = G[:, 0].reshape(X.shape)
        if has_m:
            mar[k] = G[:, 1].reshape(X.shape)
    return Volume(gx, gy, depths, vol, traces, hw, mar)


# ---------------------------------------------------------------- hacim dosyası (.elris3d)
VOLUME_EXT = ".elris3d"
VOLUME_FORMAT = "ELRIS2D_Web volume"


def save_volume(path: str, V: Volume, meta: dict | None = None) -> None:
    """Hacmi tek dosyaya yazar (sıkıştırılmış numpy ``npz``; ``np.load`` ile de okunur).
    Eksenler ve log10(ρ) dizilerinin yanında hat izleri ve ``meta`` JSON olarak saklanır.
    Önce geçici dosyaya yazılır: yarıda kesilirse eski dosya bozulmaz."""
    head = dict(meta or {})
    head.update(format=VOLUME_FORMAT, version=1, halfwidth=float(V.halfwidth),
                traces=[{"name": n, "xy": np.asarray(P, float).tolist()} for n, P in V.traces])
    extra = {} if V.margin is None else {"margin": np.asarray(V.margin, np.float32)}   # isteğe bağlı (0.1.21)
    tmp = path + ".tmp"
    try:
        with open(tmp, "wb") as fh:
            np.savez_compressed(fh, meta=np.array(json.dumps(head, ensure_ascii=False)),
                                x=np.asarray(V.x, float), y=np.asarray(V.y, float), z=np.asarray(V.z, float),
                                log10=np.asarray(V.log10, np.float32), **extra)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def load_volume(path: str) -> tuple[Volume, dict]:
    """``save_volume`` dosyasını okur: (hacim, meta). Geçersiz dosyada ``ValueError``."""
    try:
        with np.load(path, allow_pickle=False) as f:
            meta = json.loads(str(f["meta"][()]))
            x, y, z, v = (np.asarray(f[k], float) for k in ("x", "y", "z", "log10"))
            m = np.asarray(f["margin"], float) if "margin" in f.files else None
        if meta.get("format") != VOLUME_FORMAT:
            raise ValueError(tr("biçim adı farklı"))
        if not (x.ndim == y.ndim == z.ndim == 1 and v.shape == (len(z), len(y), len(x)) and v.size
                and (m is None or m.shape == v.shape)):
            raise ValueError(tr("dizi boyutları uyuşmuyor"))
        traces = [(str(t["name"]), np.asarray(t["xy"], float).reshape(-1, 2)) for t in meta.pop("traces", [])]
        return Volume(x, y, z, v, traces, float(meta.get("halfwidth", 0.0)), m), meta
    except OSError:
        raise
    except Exception as e:                      # zip/JSON/anahtar hataları: tek anlaşılır ileti
        raise ValueError(tr("{} geçerli bir ELRIS2D_Web hacim dosyası değil ({})", os.path.basename(path), e)) from e


# ---------------------------------------------------------------- izoyüzey
# küp köşeleri (i: x, j: y, k: z) ve 0–6 köşegenini paylaşan 6 dörtyüzlü
_CORNERS = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                     [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]])
_TETS = np.array([[0, 5, 1, 6], [0, 1, 2, 6], [0, 2, 3, 6], [0, 3, 7, 6], [0, 7, 4, 6], [0, 4, 5, 6]])
_OTHERS = np.array([[1, 2, 3], [0, 2, 3], [0, 1, 3], [0, 1, 2]])
# iki köşe içerideyken: bit maskesi -> (p, q içeride; r, s dışarıda)
_PAIRS = {0b0011: (0, 1, 2, 3), 0b0101: (0, 2, 1, 3), 0b1001: (0, 3, 1, 2),
          0b0110: (1, 2, 0, 3), 0b1010: (1, 3, 0, 2), 0b1100: (2, 3, 0, 1)}


def _march(ins, edge):
    """Marching tetrahedra: ``ins`` (n, 8) küp köşelerinin içeride olup olmadığı; ``edge(rows, a, b)``
    küp köşeleri a–b arasındaki kesişim. Döndürür: (m, 3, …) üçgenler."""
    out = []
    n_idx = np.arange(len(ins))
    for tet in _TETS:
        q = ins[:, tet]                     # (n, 4)
        cnt = q.sum(1)
        for c in (1, 3):                    # tek köşe ayrık: bir üçgen
            rows = n_idx[cnt == c]
            if not len(rows):
                continue
            odd = q[rows] if c == 1 else ~q[rows]
            a = np.argmax(odd, 1)
            o = _OTHERS[a]
            out.append(np.stack([edge(rows, tet[a], tet[o[:, i]]) for i in range(3)], 1))
        rows2 = n_idx[cnt == 2]
        if len(rows2):
            bits = (q[rows2] * np.array([1, 2, 4, 8])).sum(1)
            for m, (pi, qi, ri, si) in _PAIRS.items():
                rr = rows2[bits == m]
                if not len(rr):
                    continue
                pr, ps = edge(rr, tet[pi], tet[ri]), edge(rr, tet[pi], tet[si])
                qs, qr = edge(rr, tet[qi], tet[si]), edge(rr, tet[qi], tet[ri])
                out.append(np.stack([pr, ps, qs], 1))
                out.append(np.stack([pr, qs, qr], 1))
    return np.concatenate(out, 0) if out else None


def isosurface(vol: np.ndarray, x, y, z, level: float) -> np.ndarray:
    """``vol`` (nz, ny, nx) içinde ``level`` eş-yüzeyi. Döndürür: (m, 3, 3) üçgenler,
    köşe koordinatları (x, y, z) gerçek birimlerde. NaN içeren küpler atlanır."""
    V = np.asarray(vol, float)
    nz, ny, nx = V.shape
    if min(nz, ny, nx) < 2:
        return np.zeros((0, 3, 3))
    # (k, j, i) küp indeksleri
    kk, jj, ii = np.meshgrid(np.arange(nz - 1), np.arange(ny - 1), np.arange(nx - 1), indexing="ij")
    kk, jj, ii = kk.ravel(), jj.ravel(), ii.ravel()
    cv = np.stack([V[kk + c[2], jj + c[1], ii + c[0]] for c in _CORNERS], 1)      # (n, 8)
    ok = np.all(np.isfinite(cv), 1)
    above = cv > level
    cross = ok & above.any(1) & ~above.all(1)
    kk, jj, ii, cv = kk[cross], jj[cross], ii[cross], cv[cross]
    if not len(cv):
        return np.zeros((0, 3, 3))
    X, Y, Z = np.asarray(x, float), np.asarray(y, float), np.asarray(z, float)
    cp = np.stack([np.column_stack([X[ii + c[0]], Y[jj + c[1]], Z[kk + c[2]]]) for c in _CORNERS], 1)  # (n,8,3)

    def edge(rows, a, b):
        va, vb = cv[rows, a], cv[rows, b]
        t = (level - va) / np.where(vb - va == 0, 1e-12, vb - va)
        return cp[rows, a] + t[:, None] * (cp[rows, b] - cp[rows, a])
    T = _march(cv > level, edge)
    return np.zeros((0, 3, 3)) if T is None else T


def band_surface(vol: np.ndarray, x, y, z, lo: float | None = None, hi: float | None = None, attrs=()) -> np.ndarray:
    """``lo <= vol <= hi`` bölgesini saran kapalı yüzey (sınırlar yoksa dolu hacmin tamamı).
    Bölge içeride ``lo`` / ``hi`` eş-yüzeyleriyle, hacmin kenarında (ızgara sonu ya da NaN) düğümlerden
    geçen düz kapaklarla kapanır. Döndürür: (m, 3, 4 + len(attrs)); sütunlar x, y, z, değer ve ek alanlar."""
    na = len(attrs)
    lo = -np.inf if lo is None else float(lo)
    hi = np.inf if hi is None else float(hi)
    P = np.pad(np.asarray(vol, float), 1, constant_values=np.nan)
    ins = (P >= lo) & (P <= hi)                 # NaN: dışarıda
    nz, ny, nx = P.shape
    cnt = np.zeros((nz - 1, ny - 1, nx - 1), np.int8)
    for i, j, k in _CORNERS:
        cnt += ins[k:nz - 1 + k, j:ny - 1 + j, i:nx - 1 + i]
    kk, jj, ii = np.nonzero((cnt > 0) & (cnt < 8))
    if not len(kk):
        return np.zeros((0, 3, 4 + na))
    X, Y, Z = (np.pad(np.asarray(a, float), 1, mode="edge") for a in (x, y, z))
    F = [np.nan_to_num(P)] + [np.nan_to_num(np.pad(np.asarray(a, float), 1, constant_values=np.nan)) for a in attrs]
    at = [(kk + c[2], jj + c[1], ii + c[0]) for c in _CORNERS]
    cv = np.stack([P[q] for q in at], 1)
    ci = np.stack([ins[q] for q in at], 1)
    cp = np.stack([np.column_stack([X[q[2]], Y[q[1]], Z[q[0]]] + [f[q] for f in F]) for q in at], 1)

    def edge(rows, a, b):
        a, b = np.broadcast_to(a, rows.shape), np.broadcast_to(b, rows.shape)
        sw = ~ci[rows, a]
        a, b = np.where(sw, b, a), np.where(sw, a, b)       # a içeride, b dışarıda
        va, vb = cv[rows, a], cv[rows, b]
        t = np.zeros(len(rows))                              # b boşsa yüzey a düğümünde
        f = np.isfinite(vb)
        L = np.where(vb[f] < lo, lo, hi)
        t[f] = (L - va[f]) / (vb[f] - va[f])
        return cp[rows, a] + t[:, None] * (cp[rows, b] - cp[rows, a])
    T = _march(ci, edge)
    if T is None:
        return np.zeros((0, 3, 4 + na))
    n = np.cross(T[:, 1, :3] - T[:, 0, :3], T[:, 2, :3] - T[:, 0, :3])      # düğüme çöken üçgenleri at
    size = max(np.ptp(np.asarray(a, float)) / max(len(a) - 1, 1) for a in (x, y, z)) or 1.0
    T = T[np.linalg.norm(n, axis=1) > 1e-9 * size ** 2]
    if hi - lo > 4e-4:                          # sınır yüzeyi tam renk bandı sınırına düşerse renk titremesin
        T[..., 3] = np.clip(T[..., 3], lo + 1e-4, hi - 1e-4)
    return T
