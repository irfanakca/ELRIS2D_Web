"""Düzensiz (unstructured) model hücreleri: Voronoi çokgenleri ve üçgenler.

Model bölgesi (ilk–son elektrot × 0–taban derinliği) dikdörtgen bloklar yerine
çokgen hücrelere bölünür.  Düz çözüm yine düzenli FEM ağında yapılır: her FEM
hücresi, merkezini içeren model hücresine atanır (merkez model bölgesinin
dışındaysa bölgeye kıstırılır -> kenar ve taban dolgusu en yakın hücrenin
değerini alır).  Düzgünlük operatörü komşu hücre çiftleri üzerinden kurulur.

Hücre boyutu derinlikle doğrusal büyür:  h(z) = h0 + g·z
  h0 = √(a·t1)  (a: elektrot aralığı, t1: ilk katman kalınlığı)
  g  = 2·(f − 1) (f: katman kalınlık artışı; en az 0.1)

* ``voronoi``: değişken yarıçaplı Poisson-disk örneklemesi (sabit tohumlu,
  her çalıştırmada aynı) + birkaç Lloyd adımı (tohum -> hücre ağırlık merkezi;
  hücre şekillerini dengeler).  Tohumlar dört kenara göre aynalanarak Voronoi
  hücreleri model kutusuyla tam sınırlandırılır.
* ``triangle``: aynı düzensiz iç düğümler + kutu kenarlarında h(z) aralıklı
  düğümler; Delaunay üçgenlemesi + Laplace yumuşatması.  Her üçgen bir parametre.

Yalnızca numpy + scipy kullanır.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.spatial import Delaunay, Voronoi, cKDTree
from ..i18n import tr

KINDS = ("rect", "voronoi", "triangle")
_SEED = 20251   # sabit -> aynı ayarlarla her zaman aynı hücreler


@dataclass
class PolyCells:
    kind: str
    box: tuple                    # (x0, x1, zb)  derinlik + aşağı
    polys: list                   # her hücre için (k, 2) köşe dizisi [x, derinlik]
    centroids: np.ndarray         # (n, 2)
    pairs: np.ndarray             # (np, 2) komşu hücre çiftleri
    shared: np.ndarray            # (np,) ortak kenar uzunluğu
    _tree: object = None          # voronoi: tohum ağacı
    _seeds: np.ndarray = None
    _tri: object = None           # triangle: Delaunay
    _simplex_to_cell: np.ndarray = None

    @property
    def n(self) -> int:
        return len(self.polys)

    def assign(self, x: np.ndarray, z: np.ndarray) -> np.ndarray:
        """(x, derinlik) noktalarını hücre indeksine eşle (bölge dışı kıstırılır)."""
        x0, x1, zb = self.box
        ex = 1e-9 * max(1.0, x1 - x0)
        q = np.column_stack([np.clip(x, x0 + ex, x1 - ex), np.clip(z, ex, zb - ex)])
        if self.kind == "voronoi":
            return self._tree.query(q)[1].astype(int)
        s = self._tri.find_simplex(q)
        out = np.where(s >= 0, self._simplex_to_cell[np.maximum(s, 0)], -1)
        miss = out < 0
        if np.any(miss):
            out[miss] = cKDTree(self.centroids).query(q[miss])[1]
        return out.astype(int)

    def layer_index(self, layer_depths: np.ndarray) -> np.ndarray:
        """Hücre merkezinin düştüğü katman (derinlikle sönüm için)."""
        return np.minimum(np.searchsorted(layer_depths, self.centroids[:, 1]), len(layer_depths) - 1)


# --------------------------------------------------------------------------
def build_cells(kind: str, x0: float, x1: float, layer_depths: np.ndarray, unit: float,
                max_cells: int | None = None, density: float = 1.0) -> PolyCells:
    """density d: yüzey hücre boyutu 1/d, derinlikle büyüme 1/d kat (katmanlar
    make_model'de zaten 1/d inceltilmiş ve büyümesi √d yavaşlatılmış gelir)."""
    if kind not in ("voronoi", "triangle"):
        raise ValueError(tr("hücre tipi {!r} desteklenmiyor", kind))
    d = max(float(density or 1.0), 1e-3)
    layer_depths = np.asarray(layer_depths, float)
    zb = float(layer_depths[-1])
    t1 = float(layer_depths[0]) * d                  # sıklık öncesi ilk katman
    th = np.diff(np.concatenate([[0.0], layer_depths]))
    f = th[-1] / th[-2] if len(th) >= 3 and th[-2] > 0 else 1.1
    h0 = max(np.sqrt(unit * t1), 0.3 * unit) / d
    g = max(0.1 / d, 2.0 * (f - 1.0) / np.sqrt(d))
    scale = 1.0
    for _ in range(12):
        size = (lambda z, s=scale: s * (h0 + g * np.asarray(z)))
        cells = (_voronoi if kind == "voronoi" else _triangles)(float(x0), float(x1), zb, size)
        if max_cells is None or cells.n <= max_cells:
            break
        scale *= 1.2
    return cells


def _poisson(x0, x1, zb, size, margin=0.0, k=8):
    """Değişken yarıçaplı Poisson-disk noktaları (açgözlü inceltme).
    Adaylar derinlik bantlarında yoğunluk ~ k / h(z)^2 ile üretilir; rastgele
    sırayla gezilir, kabul edilen noktanın 0.85·h yarıçapındaki adaylar elenir."""
    rng = np.random.default_rng(_SEED)
    W = x1 - x0
    cand = []
    z = 0.0
    while z < zb:
        dz = min(0.5 * float(size(z)), zb - z)
        n = int(np.ceil(k * W * dz / float(size(z + 0.5 * dz)) ** 2))
        cand.append(np.column_stack([x0 + W * rng.random(n), z + dz * rng.random(n)]))
        z += dz
    C = np.vstack(cand)
    if margin > 0:   # kenar düğümlerine çok yakın iç noktalar olmasın
        hz = size(C[:, 1])
        ok = ((C[:, 0] - x0 > margin * hz) & (x1 - C[:, 0] > margin * hz)
              & (C[:, 1] > margin * size(0.0)) & (zb - C[:, 1] > margin * hz))
        C = C[ok]
    C = C[rng.permutation(len(C))]
    r = 0.85 * size(C[:, 1])
    nbrs = cKDTree(C).query_ball_point(C, r)
    alive = np.ones(len(C), bool)
    keep = []
    for i in range(len(C)):
        if alive[i]:
            keep.append(i)
            alive[nbrs[i]] = False
    return C[keep]


def _poly_area_centroid(P: np.ndarray):
    x, y = P[:, 0], P[:, 1]
    x2, y2 = np.roll(x, -1), np.roll(y, -1)
    c = x * y2 - x2 * y
    A = 0.5 * c.sum()
    if abs(A) < 1e-15:
        return 0.0, P.mean(axis=0)
    return abs(A), np.array([((x + x2) * c).sum(), ((y + y2) * c).sum()]) / (6 * A)


def _bounded_voronoi(S, x0, x1, zb):
    """Kutuya sınırlı Voronoi: tohumları dört kenara göre aynala."""
    n = len(S)
    mir = [S,
           np.column_stack([2 * x0 - S[:, 0], S[:, 1]]), np.column_stack([2 * x1 - S[:, 0], S[:, 1]]),
           np.column_stack([S[:, 0], -S[:, 1]]), np.column_stack([S[:, 0], 2 * zb - S[:, 1]])]
    vor = Voronoi(np.vstack(mir))
    polys, cents = [], []
    for i in range(n):
        P = vor.vertices[vor.regions[vor.point_region[i]]].copy()
        P[:, 0] = np.clip(P[:, 0], x0, x1)
        P[:, 1] = np.clip(P[:, 1], 0.0, zb)
        c = P.mean(axis=0)
        P = P[np.argsort(np.arctan2(P[:, 1] - c[1], P[:, 0] - c[0]))]
        polys.append(P)
        cents.append(_poly_area_centroid(P)[1])
    return vor, polys, np.array(cents)


def _voronoi(x0, x1, zb, size, lloyd=5) -> PolyCells:
    S = _poisson(x0, x1, zb, size)
    for _ in range(lloyd):          # Lloyd: tohumları hücre merkezlerine taşı
        _, _, cents = _bounded_voronoi(S, x0, x1, zb)
        S = cents
    vor, polys, cents = _bounded_voronoi(S, x0, x1, zb)
    n = len(S)
    rp = vor.ridge_points
    inner = (rp[:, 0] < n) & (rp[:, 1] < n)
    pairs = rp[inner]
    rv = [vor.ridge_vertices[k] for k in np.nonzero(inner)[0]]
    L = np.array([np.linalg.norm(vor.vertices[a] - vor.vertices[b]) if a >= 0 and b >= 0 else 0.0 for a, b in rv])
    ok = L > 1e-9 * (x1 - x0)
    return PolyCells("voronoi", (x0, x1, zb), polys, cents, pairs[ok], L[ok],
                     _tree=cKDTree(S), _seeds=S)


def _edge_nodes(a, b, hfun):
    """a'dan b'ye (1B) h(t) aralıklı düğümler, uçlar dahil, eşit dağıtılmış."""
    t = [a]
    while t[-1] < b:
        t.append(t[-1] + float(hfun(t[-1])))
    t = np.array(t)
    return a + (t - a) * (b - a) / (t[-1] - a)    # son düğüm tam b'ye otursun (hafif sıkıştırma)


def _triangles(x0, x1, zb, size, smooth=4) -> PolyCells:
    W = x1 - x0
    top = _edge_nodes(x0, x1, lambda x: size(0.0))
    bot = _edge_nodes(x0, x1, lambda x: size(zb))
    side = _edge_nodes(0.0, zb, size)[1:-1]
    B = np.vstack([np.column_stack([top, np.zeros_like(top)]),
                   np.column_stack([bot, np.full_like(bot, zb)]),
                   np.column_stack([np.full_like(side, x0), side]),
                   np.column_stack([np.full_like(side, x1), side])])
    I = _poisson(x0, x1, zb, size, margin=0.45)
    P = np.vstack([B, I])
    nb = len(B)
    for _ in range(smooth):          # Laplace yumuşatma (sınır düğümleri sabit)
        tri = Delaunay(P)
        ptr, idx = tri.vertex_neighbor_vertices
        Q = P.copy()
        for i in range(nb, len(P)):
            Q[i] = P[idx[ptr[i]:ptr[i + 1]]].mean(axis=0)
        P = Q
    tri = Delaunay(P)
    T = tri.simplices
    u, v = P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]]
    A = 0.5 * np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])
    keep = A > 1e-9 * W * zb
    s2c = np.full(len(T), -1, int)
    s2c[keep] = np.arange(keep.sum())
    polys = [P[t] for t in T[keep]]
    cents = np.array([p.mean(axis=0) for p in polys])
    pairs, L = [], []
    for s in np.nonzero(keep)[0]:
        for k, nbr in enumerate(tri.neighbors[s]):
            if nbr > s and keep[nbr]:
                e = np.delete(T[s], k)                 # komşu karşısındaki kenar
                pairs.append((s2c[s], s2c[nbr]))
                L.append(np.linalg.norm(P[e[0]] - P[e[1]]))
    return PolyCells("triangle", (x0, x1, zb), polys, cents,
                     np.array(pairs, int).reshape(-1, 2), np.array(L), _tri=tri, _simplex_to_cell=s2c)


# --------------------------------------------------------------------------
def roughness_poly(cells: PolyCells, layer_depths: np.ndarray, vh_ratio: float, depth_damping: float):
    """Komşu çiftleri için fark operatörü C ve satır ağırlıkları.

    Ağırlık = yön (yatay 1, düşey vh_ratio; ara yönler cos²/sin² ile) ×
    derinlikle sönüm × (ortak kenar / merkezler arası uzaklık, ortalaması 1).
    """
    from scipy.sparse import csr_matrix
    p = cells.pairs
    m = len(p)
    d = cells.centroids[p[:, 1]] - cells.centroids[p[:, 0]]
    dist = np.hypot(d[:, 0], d[:, 1]) + 1e-12
    c2 = (d[:, 0] / dist) ** 2
    wdir = c2 + vh_ratio * (1.0 - c2)
    lay = cells.layer_index(layer_depths)
    wdep = depth_damping ** (0.5 * (lay[p[:, 0]] + lay[p[:, 1]]))
    geo = cells.shared / dist
    geo = geo / np.mean(geo) if m else geo
    w = wdir * wdep * np.clip(geo, 0.2, 5.0)
    rows = np.repeat(np.arange(m), 2)
    C = csr_matrix((np.tile([-1.0, 1.0], m), (rows, p.ravel())), shape=(m, cells.n))
    nh = int(np.sum(c2 >= 0.5))
    return C, w, nh
