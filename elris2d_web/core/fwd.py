"""2.5B özdirenç düz çözümü ve Jacobian (duyarlılık) hesabı.

Yöntem
------
* Yapılandırılmış dikdörtgen ağ, her hücre 2 doğrusal üçgene bölünür (FEM);
  topografya düğümlerin düşeyde kaydırılmasıyla (bozulmuş ağ) uygulanır.
* 2.5B: y-yönünde Fourier-kosinüs dönüşümü; her dalga sayısı k için
      -div(s grad u) + k^2 s u = (I/2) delta
  çözülür. Ters dönüşüm Kemna (2000) tipi Gauss-Legendre + Gauss-Laguerre
  karesel kuralıyla yapılır.
* Yan ve alt sınırlarda karışık (Dey & Morrison 1979) sınır koşulu.
* Matris simetrik pozitif tanımlı ve bantlıdır: LAPACK bantlı Cholesky
  (dpbtrf/dpbtrs). Bir faktörizasyon, tüm elektrotlar çoklu sağ taraf.
  Dalga sayıları paralel iş parçacıklarında çözülür (LAPACK GIL bırakır).
* Görünür özdirenç sayısal geometrik faktörle hesaplanır:
      rho_a = rho0 * V(model) / V(homojen rho0)   (aynı ağ)
  böylece ayrıklaştırma hataları büyük ölçüde sadeleşir.
* Jacobian karşıtlık (reciprocity) ilkesiyle ek çözüm gerektirmeden.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
from .fastlapack import pbtrf_lower, pbtrs_lower, BACKEND as LAPACK_BACKEND
from scipy.special import k0e, k1e, roots_laguerre, roots_legendre

from .datfile import Survey, median_depth
from ..i18n import tr

NTHREADS = max(1, min(8, (os.cpu_count() or 2)))


# --------------------------------------------------------------------------
# Dalga sayıları
# --------------------------------------------------------------------------
def wavenumbers(rmin: float, rmax: float, n_leg: int = 5, n_lag: int = 4):
    """(k, w): phi(r) = sum w_i * u~(k_i) ;  (2/pi) çarpanı ağırlıklara dahil."""
    k0 = 1.0 / (2.0 * rmin)
    # [0,k0]: k = k0 t^2  (K0'ın log tekilliğini yumuşatır)
    t, wt = roots_legendre(n_leg)
    t = 0.5 * (t + 1.0)
    wt = 0.5 * wt
    k1 = k0 * t ** 2
    w1 = wt * 2.0 * k0 * t
    # [k0,inf): k = k0 + u/(2 rmin) ... üstel azalma ~ exp(-k r), r>=rmin
    u, wu = roots_laguerre(n_lag)
    k2 = k0 + u / (2.0 * rmin)
    w2 = wu * np.exp(u) / (2.0 * rmin)
    k = np.concatenate([k1, k2])
    w = np.concatenate([w1, w2]) * (2.0 / np.pi)
    return k, w


def _refine_wavenumbers(rmin, rmax):
    """Homojen yarı-uzay için 1/r analitiğine göre ağırlıkları en küçük
    kareler ile düzelt (Xu vd. 2000 fikri). Kararlı ve hızlı."""
    k, w = wavenumbers(rmin, rmax)
    r = np.geomspace(rmin, max(rmax, 2 * rmin) * 1.5, 60)
    A = k0e(np.outer(r, k)) * np.exp(-np.outer(r, k))   # K0(kr)
    b = 1.0 / r
    # göreli hata minimize: satırları r ile ölçekle
    Aw = A * r[:, None]
    bw = np.ones_like(r)
    # w civarında düzenlileştirilmiş LS (pozitiflik korunur)
    lam = 1e-6
    M = Aw.T @ Aw + lam * np.diag(1.0 / np.maximum(w, 1e-12) ** 2)
    rhs = Aw.T @ bw + lam * (1.0 / np.maximum(w, 1e-12) ** 2) * w
    w2 = np.linalg.solve(M, rhs)
    if np.all(w2 > 0) and np.max(np.abs(Aw @ w2 - 1)) < np.max(np.abs(Aw @ w - 1)):
        w = w2
    return k, w


# --------------------------------------------------------------------------
# Model (parametre blokları)
# --------------------------------------------------------------------------
@dataclass
class ModelGrid:
    col_edges: np.ndarray        # sütun sınırları (x)
    layer_depths: np.ndarray     # katman tabanları (derinlik, + aşağı) len = nlay
    col_range: np.ndarray        # (nlay,2) her katmanda aktif sütun aralığı [c0,c1]
    block_index: list            # her katman için sütun->blok indeksi dizisi
    nblocks: int
    blocks: np.ndarray           # (nb, 5): layer, c0, c1 (sütun aralığı), xmin,xmax (görsel)
    cells: object = None         # PolyCells (voronoi / triangle); None -> dikdörtgen bloklar

    @property
    def kind(self) -> str:
        return self.cells.kind if self.cells is not None else "rect"

    def layer_of_block(self) -> np.ndarray:
        return self.blocks[:, 0].astype(int)


FIRST_LAYER_MIN, FIRST_LAYER_MAX = 0.15, 1.0   # ilk katman kalınlığı / elektrot aralığı
DENSITY_MIN, DENSITY_MAX = 0.5, 4.0            # model sıklığı çarpanı


def _density_opts(o: dict) -> dict:
    """Model sıklığı d: ilk katman 1/d inceliğinde, kalınlık artışı (f-1)/√d,
    blok/veri sınırı d² kat; dikdörtgende elektrot aralığı başına ≈ d sütun.
    d = 1 eski davranışın aynısıdır."""
    d = float(np.clip(o.get("density") or 1.0, DENSITY_MIN, DENSITY_MAX))
    o = dict(o, density=d)
    if d != 1.0:
        o["layer_factor"] = 1.0 + (float(o["layer_factor"]) - 1.0) / np.sqrt(d)
        o["max_block_ratio"] = float(o["max_block_ratio"]) * d * d
        if o["first_layer"]:
            o["first_layer"] = float(o["first_layer"]) / d
    return o


def make_model(survey: Survey, opts: dict | None = None) -> ModelGrid:
    o = {"first_layer": None, "first_layer_factor": 0.5, "layer_factor": 1.10, "depth_factor": 1.0,
         "half_width": False, "trapezoid": True, "max_block_ratio": 10.0, "cell_kind": "rect", "density": 1.0}
    if opts:
        o.update({k: v for k, v in opts.items() if v is not None})
    o = _density_opts(o)
    if o["cell_kind"] in ("voronoi", "triangle"):
        return _make_poly_model(survey, o)
    el = survey.electrodes()
    ex = np.unique(np.round(el[:, 0], 6))
    d = o["density"]
    per = (2 if o["half_width"] else 1) * d          # elektrot aralığı başına sütun
    if per >= 1.5:
        k = int(per + 0.5)
        sub = ex[:-1, None] + np.diff(ex)[:, None] * (np.arange(k) / k)[None, :]
        edges = np.concatenate([sub.ravel(), ex[-1:]])
    elif per < 0.75 and len(ex) > 4:                  # seyrek: iki aralıkta bir sütun
        edges = np.concatenate([ex[:-1:2], ex[-1:]])
    else:
        edges = ex.copy()
    mg = _build_model(survey, edges, o)
    # blok sayısı / veri sayısı oranı sınırı -> sütunları birleştir
    while mg.nblocks > o["max_block_ratio"] * survey.n and len(edges) > 4:
        edges = np.concatenate([edges[:-1:2], edges[-1:]])
        mg = _build_model(survey, edges, o)
    return mg


def _make_poly_model(survey: Survey, o: dict) -> ModelGrid:
    """Voronoi / üçgen hücreli model.  Katman derinlikleri (ilk katman, artış,
    derinlik çarpanı) dikdörtgen modelle aynı kurallarla belirlenir ve FEM ağının
    düşey düğümleri olarak da kullanılır; hücreler ilk–son elektrot arasını tam
    genişlikte kaplar."""
    from .cells import build_cells
    ex = np.unique(np.round(survey.electrodes()[:, 0], 6))
    base = _build_model(survey, ex.copy(), {**o, "trapezoid": False})
    cells = build_cells(o["cell_kind"], float(ex[0]), float(ex[-1]), base.layer_depths, survey.unit,
                        max_cells=int(max(50, o["max_block_ratio"] * survey.n)), density=o["density"])
    lay = cells.layer_index(base.layer_depths)
    bb = np.array([(p[:, 0].min(), p[:, 0].max()) for p in cells.polys])
    blocks = np.column_stack([lay, -np.ones(cells.n), -np.ones(cells.n), bb[:, 0], bb[:, 1]])
    return ModelGrid(base.col_edges, base.layer_depths, base.col_range, base.block_index,
                     cells.n, blocks, cells)


def _build_model(survey: Survey, edges: np.ndarray, o: dict) -> ModelGrid:
    doi = median_depth(survey) * o["depth_factor"]
    # ilk katman kalınlığı = çarpan × elektrot aralığı (0.15–1); "first_layer" (m) verilirse o geçerli
    fac = float(np.clip(o["first_layer_factor"], FIRST_LAYER_MIN, FIRST_LAYER_MAX))
    dens = float(o.get("density") or 1.0)
    t1 = o["first_layer"] or fac * survey.unit / dens
    # Kalınlıklar: t1, t1, t1*f, t1*f^2, ...
    depths = [t1]
    th = t1
    nmax = int(min(160, 60 * max(1.0, dens)))
    while depths[-1] < 0.98 * doi.max() and len(depths) < nmax:
        if len(depths) >= 2:
            th *= o["layer_factor"]
        depths.append(depths[-1] + th)
    depths = np.array(depths)
    nlay = len(depths)
    ncol = len(edges) - 1
    tops = np.concatenate([[0.0], depths[:-1]])
    mid = survey.midpoints()
    col_range = np.zeros((nlay, 2), int)
    for l in range(nlay):
        if not o["trapezoid"] or l < 2:
            sel = np.ones_like(doi, bool) if l < 2 else doi >= tops[l]
        else:
            sel = doi >= tops[l]
        if not o["trapezoid"]:
            c0, c1 = 0, ncol - 1
        elif not np.any(sel):
            c0, c1 = col_range[l - 1]
        else:
            xm0, xm1 = mid[sel].min(), mid[sel].max()
            c0 = int(np.searchsorted(edges, xm0, side="right") - 1)
            c1 = int(np.searchsorted(edges, xm1, side="left") - 1)
            margin = 0 if l < 2 else 1
            c0 = max(0, c0 - margin)
            c1 = min(ncol - 1, max(c0, c1 + margin))
            if l > 0:  # trapez: üst katmandan geniş olamaz
                c0 = max(c0, col_range[l - 1, 0])
                c1 = min(c1, col_range[l - 1, 1])
                c1 = max(c1, c0)
        col_range[l] = (c0, c1)
    blocks = []
    block_index = []
    nb = 0
    for l in range(nlay):
        c0, c1 = col_range[l]
        idx = np.empty(ncol, int)
        for c in range(c0, c1 + 1):
            blocks.append((l, c, c, edges[c], edges[c + 1]))
            idx[c] = nb
            nb += 1
        idx[:c0] = idx[c0]
        idx[c1 + 1:] = idx[c1]
        block_index.append(idx)
    return ModelGrid(edges, depths, col_range, block_index, nb, np.array(blocks, float))


# --------------------------------------------------------------------------
# Sonlu eleman ağı
# --------------------------------------------------------------------------
def _subdivide(points: np.ndarray, hmax: float) -> np.ndarray:
    out = [points[0]]
    for a, b in zip(points[:-1], points[1:]):
        n = max(1, int(np.ceil((b - a) / hmax - 1e-9)))
        out.extend(a + (b - a) * np.arange(1, n + 1) / n)
    return np.array(out)


def _padding(start: float, h0: float, dist: float, growth: float = 1.6, ncap: int = 14):
    pts = []
    x, h = start, h0
    while abs(x - start) < dist and len(pts) < ncap:
        h *= growth
        x = x + h
        pts.append(x)
    return np.array(pts)


class FEMesh:
    def __init__(self, survey: Survey, model: ModelGrid, nodes_per_spacing: int = 4,
                 topo: bool = True):
        el = survey.electrodes()
        ex = np.unique(np.round(el[:, 0], 6))
        unit = survey.unit
        gaps = np.diff(ex)
        gpos = gaps[gaps > 1e-9]
        h = min(unit, np.median(gpos) if len(gpos) else unit) / nodes_per_spacing
        # güvenlik: yatayda en çok ~6000 çekirdek düğüm
        h = max(h, (ex[-1] - ex[0]) / 6000.0)
        core = np.unique(np.concatenate([ex, model.col_edges]))
        xc = _subdivide(core, h)
        span = xc[-1] - xc[0]
        hl = xc[1] - xc[0]
        hr = xc[-1] - xc[-2]
        left = xc[0] - _padding(0, hl, 3 * span)
        right = xc[-1] + _padding(0, hr, 3 * span)
        self.xn = np.concatenate([left[::-1], xc, right])

        # derinlik düğümleri: yüzeyde ince, katman sınırları dahil
        zb = model.layer_depths[-1]
        dz0 = min(h, model.layer_depths[0] / 2.0)
        z = [0.0]
        dz = dz0
        while z[-1] < zb * 1.0001:
            z.append(z[-1] + dz)
            dz *= 1.12
        zs = np.unique(np.concatenate([np.array(z)[np.array(z) < zb], model.layer_depths]))
        # katman sınırlarının çok yakınındaki ara düğümleri sil
        keep = [zs[0]]
        for v in zs[1:]:
            if v - keep[-1] > 0.25 * dz0 or np.any(np.isclose(v, model.layer_depths)):
                if np.any(np.isclose(v, model.layer_depths)) and v - keep[-1] <= 0.25 * dz0 and len(keep) > 1:
                    keep[-1] = v
                else:
                    keep.append(v)
        zs = np.array(keep)
        hb = zs[-1] - zs[-2]
        zpad = zs[-1] + _padding(0, hb, 3 * max(span, zb))
        self.zn = np.concatenate([zs, zpad])

        nx, nz = len(self.xn), len(self.zn)
        self.nx, self.nz = nx, nz
        self.n = nx * nz
        self.bw = nz + 1  # üst bant genişliği

        # topografya
        elev = np.zeros(nx)
        self.has_topo = False
        if topo and survey.topo is not None and len(survey.topo) > 1:
            tp = survey.topo[np.argsort(survey.topo[:, 0])]
            elev = np.interp(self.xn, tp[:, 0], tp[:, 1])
            self.has_topo = True
        self.elev = elev
        zmax = self.zn[-1]
        decay = np.clip(1.0 - self.zn / (2.0 * zb + 1e-9), 0.0, 1.0)  # derinlikle sönen kayma
        decay[self.zn > 2 * zb] = 0.0
        X = np.repeat(self.xn[:, None], nz, axis=1)
        Zc = (elev - elev.mean())[:, None] * decay[None, :] - self.zn[None, :]
        self.X, self.Z = X, Zc  # Z: yükseklik (yukarı +), yerel referans

        # üçgenler
        i, j = np.meshgrid(np.arange(nx - 1), np.arange(nz - 1), indexing="ij")
        i, j = i.ravel(), j.ravel()
        n00 = i * nz + j
        n10 = (i + 1) * nz + j
        n01 = i * nz + j + 1
        n11 = (i + 1) * nz + j + 1
        alt = (i + j) % 2 == 0
        t1 = np.where(alt[:, None], np.column_stack([n00, n10, n11]), np.column_stack([n00, n10, n01]))
        t2 = np.where(alt[:, None], np.column_stack([n00, n11, n01]), np.column_stack([n10, n11, n01]))
        self.tri = np.vstack([t1, t2])
        ncell = (nx - 1) * (nz - 1)
        self.tri_cell = np.concatenate([np.arange(ncell), np.arange(ncell)])
        self.cell_ij = np.column_stack([i, j])

        # yerel matrisler
        xy = np.column_stack([self.X.ravel(), self.Z.ravel()])
        P = xy[self.tri]  # (nt,3,2)
        b = np.stack([P[:, 1, 1] - P[:, 2, 1], P[:, 2, 1] - P[:, 0, 1], P[:, 0, 1] - P[:, 1, 1]], 1)
        c = np.stack([P[:, 2, 0] - P[:, 1, 0], P[:, 0, 0] - P[:, 2, 0], P[:, 1, 0] - P[:, 0, 0]], 1)
        area = 0.5 * np.abs(b[:, 0] * c[:, 1] - b[:, 1] * c[:, 0])
        self.area = area
        self.G = (b[:, :, None] * b[:, None, :] + c[:, :, None] * c[:, None, :]) / (4 * area[:, None, None])
        self.M = area[:, None, None] / 12.0 * (np.ones((3, 3)) + np.eye(3))

        # sınır kenarları (sol, sağ, alt) -> karışık sınır koşulu
        self._setup_boundary(xy)

        # bantlı birleştirme indeksleri (alt form, Fortran sırası:
        #   ab[p-q, q] = A[p,q], p>=q ; bellekte q*(u+1) + (p-q))
        nt = len(self.tri)
        p = np.repeat(self.tri, 3, axis=1).reshape(nt, 9)
        q = np.tile(self.tri, (1, 3)).reshape(nt, 9)
        self._mask = (p >= q)
        u = self.bw
        self._flat = (q * (u + 1) + (p - q))[self._mask]

        # elektrot düğümleri
        self.survey_center = 0.5 * (ex[0] + ex[-1])
        self._elec_x = ex
        self.elec_nodes = {}
        for x in ex:
            ii = int(np.argmin(np.abs(self.xn - x)))
            self.elec_nodes[round(float(x), 6)] = ii * nz  # yüzey düğümü (j=0)

        # hücre -> model bloğu
        cx = 0.5 * (self.xn[i] + self.xn[i + 1])
        cz = 0.5 * (self.zn[j] + self.zn[j + 1])
        lay = np.searchsorted(model.layer_depths, cz - 1e-9 * (1 + cz), side="left")
        lay = np.minimum(lay, len(model.layer_depths) - 1)
        col = np.clip(np.searchsorted(model.col_edges, cx, side="right") - 1, 0, len(model.col_edges) - 2)
        if model.cells is not None:      # Voronoi / üçgen: merkezi içeren hücre
            bi = model.cells.assign(cx, cz)
        else:
            bi = np.empty(ncell, int)
            for l in range(len(model.layer_depths)):
                s = lay == l
                bi[s] = model.block_index[l][col[s]]
        self.cell_block = bi
        self.tri_block = bi[self.tri_cell]
        self.nblocks = model.nblocks

    def _setup_boundary(self, xy):
        nx, nz = self.nx, self.nz
        edges = []
        for j in range(nz - 1):          # sol
            edges.append((0 * nz + j, 0 * nz + j + 1))
            edges.append(((nx - 1) * nz + j, (nx - 1) * nz + j + 1))  # sağ
        for i in range(nx - 1):          # alt
            edges.append((i * nz + nz - 1, (i + 1) * nz + nz - 1))
        edges = np.array(edges)
        # hangi üçgen? her iki düğümü de içeren
        tri = self.tri
        key = {}
        for t, (a, b, c) in enumerate(tri):
            for e in ((a, b), (b, c), (a, c)):
                key[(min(e), max(e))] = t
        et = np.array([key[(min(a, b), max(a, b))] for a, b in edges])
        la = np.array([np.where(tri[t] == a)[0][0] for t, (a, b) in zip(et, edges)])
        lb = np.array([np.where(tri[t] == b)[0][0] for t, (a, b) in zip(et, edges)])
        pa, pb = xy[edges[:, 0]], xy[edges[:, 1]]
        L = np.hypot(*(pb - pa).T)
        mid = 0.5 * (pa + pb)
        tvec = (pb - pa) / L[:, None]
        nrm = np.column_stack([tvec[:, 1], -tvec[:, 0]])
        # dışa doğru normal: ağ merkezinden uzaklaşan
        cen = np.array([0.5 * (self.xn[0] + self.xn[-1]), -0.5 * self.zn[-1]])
        flip = np.sum(nrm * (mid - cen), 1) < 0
        nrm[flip] *= -1
        self.b_tri, self.b_la, self.b_lb, self.b_L = et, la, lb, L
        self.b_mid, self.b_nrm = mid, nrm

    def robin_local(self, k: float, src_x: float):
        """Sınır terimi yerel matrise eklenecek (tri, a, b, değer) dizileri."""
        src = np.array([src_x, 0.0])
        d = self.b_mid - src
        r = np.hypot(d[:, 0], d[:, 1])
        cos = np.sum(d * self.b_nrm, 1) / r
        alpha = k * k1e(k * r) / k0e(k * r) * np.clip(cos, 0, None)
        v = alpha * self.b_L / 6.0
        return v

    def local_matrices(self, k: float) -> np.ndarray:
        Ke = self.G + (k * k) * self.M
        v = self.robin_local(k, self.survey_center)
        t, a, b = self.b_tri, self.b_la, self.b_lb
        np.add.at(Ke, (t, a, a), 2 * v)
        np.add.at(Ke, (t, b, b), 2 * v)
        np.add.at(Ke, (t, a, b), v)
        np.add.at(Ke, (t, b, a), v)
        return Ke

    def assemble_banded(self, Ke: np.ndarray, sigma_tri: np.ndarray) -> np.ndarray:
        vals = (Ke.reshape(len(self.tri), 9) * sigma_tri[:, None])[self._mask]
        ab = np.bincount(self._flat, weights=vals, minlength=(self.bw + 1) * self.n)
        return ab.reshape(self.n, self.bw + 1).T  # F-sıralı (u+1, n)


# --------------------------------------------------------------------------
# Düz çözücü
# --------------------------------------------------------------------------
class Forward:
    """Bir ölçü seti + model ızgarası için düz çözüm ve Jacobian."""

    def __init__(self, survey: Survey, model: ModelGrid, nodes_per_spacing: int = 4,
                 n_leg: int = 5, n_lag: int = 4):
        self.survey = survey
        self.model = model
        self.mesh = m = FEMesh(survey, model, nodes_per_spacing)
        ex = m._elec_x
        d = np.diff(ex)
        rmin = max(np.min(d[d > 0]) if len(d) else survey.unit, 1e-6)
        rmax = ex[-1] - ex[0]
        self.k, self.w = wavenumbers(rmin, rmax, n_leg, n_lag)
        self.Ke = [m.local_matrices(kk) for kk in self.k]

        # ölçüm -> elektrot indeksleri (-1 = uzak)
        idx = {x: i for i, x in enumerate(np.round(ex, 6))}
        self.n_el = len(ex)
        self.el_nodes = np.array([m.elec_nodes[round(float(x), 6)] for x in ex])

        def mapi(arr):
            out = np.full(len(arr), -1)
            ok = ~np.isnan(arr)
            out[ok] = [idx[round(float(v), 6)] for v in arr[ok]]
            return out

        self.A, self.B = mapi(survey.ax), mapi(survey.bx)
        self.Mi, self.Ni = mapi(survey.mx), mapi(survey.nx)
        # Jacobian için gereken elektrot çiftleri
        terms = []  # (veri, çift_no, işaret)
        pairs = {}
        for di in range(survey.n):
            for s_, r_, sg in ((self.A[di], self.Mi[di], 1), (self.A[di], self.Ni[di], -1),
                               (self.B[di], self.Mi[di], -1), (self.B[di], self.Ni[di], 1)):
                if s_ < 0 or r_ < 0:
                    continue
                key = (min(s_, r_), max(s_, r_))
                if key not in pairs:
                    pairs[key] = len(pairs)
                terms.append((di, pairs[key], sg))
        self.pairs = np.array(list(pairs.keys()), int).reshape(-1, 2)
        t = np.array(terms)
        from scipy.sparse import csr_matrix
        self.T = csr_matrix((t[:, 2].astype(float), (t[:, 0], t[:, 1])),
                            shape=(survey.n, len(self.pairs)))
        # üçgen -> blok toplama matrisi
        nt = len(m.tri)
        # --- blok-düğüm yapısı: her blok için kendi düğümleri üzerinde yerel
        #     birleştirilmiş matris K_b. Satır = (blok, düğüm) çifti, bloklara göre sıralı.
        nb = model.nblocks
        key = (m.tri_block[:, None].astype(np.int64) * m.n + m.tri).ravel()
        ukey, inv = np.unique(key, return_inverse=True)
        self._row_node = (ukey % m.n).astype(np.int64)
        row_block = (ukey // m.n).astype(np.int64)
        self._tri_rows = inv.reshape(-1, 3)
        R = len(ukey)
        self._blk_ptr = np.searchsorted(row_block, np.arange(nb + 1))
        rr = np.repeat(self._tri_rows, 3, axis=1).ravel()
        cc = np.tile(self._tri_rows, (1, 3)).ravel()
        Kbn = [csr_matrix((Ke.reshape(-1), (rr, cc)), shape=(R, R)) for Ke in self.Ke]
        # Kn = Kbn @ Sel : (R x n) -> Qn = Kn @ U doğrudan, ara gather yok
        Sel = csr_matrix((np.ones(R), (np.arange(R), self._row_node)), shape=(R, m.n))
        Bsum = csr_matrix((np.ones(R, np.float32), (row_block, np.arange(R))), shape=(nb, R))
        # paralel iş parçaları: blok sınırlarına hizalı, dengeli satır aralıkları
        nth = NTHREADS
        target = max(1, R // (nth * 3))
        cuts = [0]
        for b in range(1, nb):
            if self._blk_ptr[b] - self._blk_ptr[cuts[-1]] >= target:
                cuts.append(b)
        cuts.append(nb)
        ptr = self._blk_ptr
        self._chunks = []
        for i in range(len(cuts) - 1):
            b0, b1 = cuts[i], cuts[i + 1]
            s, e = int(ptr[b0]), int(ptr[b1])
            self._chunks.append({
                "b0": b0, "b1": b1, "rows": self._row_node[s:e],
                "K": [(K[s:e] @ Sel).tocsr() for K in Kbn],
                "B": Bsum[b0:b1, s:e].tocsr(),
                "loc": ptr[b0:b1 + 1] - s,
            })
        self._chunks.sort(key=lambda c: -len(c["rows"]))   # büyükler önce
        # GEMM (tüm elektrot çiftleri) sadece ne^2 küçükse daha ucuz
        self._use_gemm = self.n_el ** 2 < 4 * max(1, len(self.pairs))
        self._pool = ThreadPoolExecutor(NTHREADS)
        self.precise = False   # True: Jacobian ürünleri float64
        self._V0 = None
        self.rho0 = None

    # -- temel çözüm
    def _solve_k(self, ik: int, sigma_tri: np.ndarray):
        m = self.mesh
        ab = m.assemble_banded(self.Ke[ik], sigma_tri)
        cb = pbtrf_lower(ab)
        rhs = np.zeros((m.n, self.n_el), order="F")
        rhs[self.el_nodes, np.arange(self.n_el)] = 0.5
        return pbtrs_lower(cb, rhs)

    def _block_products(self, ik, U):
        """S[b, pair] = U_I[N_b]^T K_b(k) U_M[N_b]   (K_b: blok b'nin yerel matrisi).

        Her iş parçası bir blok öbeğini işler: satır toplama, seyrek çarpım,
        çift çarpımı ve blok toplamı tamamen paralel (numpy/scipy GIL bırakır).
        Bellek trafiğini azaltmak için float32 (Jacobian için ~1e-6 doğruluk).
        """
        U64 = np.ascontiguousarray(U)                      # (n, ne) C-sıralı
        dt = np.float64 if self.precise else np.float32
        I, Mm = self.pairs[:, 0], self.pairs[:, 1]
        npair = len(I)
        S = np.empty((self.model.nblocks, npair))
        gemm = self._use_gemm

        def job(c):
            Pa = U64[c["rows"]].astype(dt, copy=False)         # (r, ne)
            Qa = (c["K"][ik] @ U64).astype(dt, copy=False)     # (r, ne) float64'te (iptal hatası yok)
            b0, b1 = c["b0"], c["b1"]
            if gemm:
                loc = c["loc"]
                for b in range(b0, b1):
                    s, e = loc[b - b0], loc[b - b0 + 1]
                    full = Pa[s:e].T @ Qa[s:e]
                    S[b] = full[I, Mm]
                return
            ch = max(1, int(6e6 // max(len(Pa), 1)))
            for p0 in range(0, npair, ch):
                sl = slice(p0, p0 + ch)
                X = Pa[:, I[sl]]
                X *= Qa[:, Mm[sl]]
                S[b0:b1, sl] = c["B"] @ X              # blok toplamı

        list(self._pool.map(job, self._chunks))
        return S

    def _voltages(self, phi_el: np.ndarray) -> np.ndarray:
        """phi_el: (n_el, n_el) elektrotlar arası potansiyel matrisi."""
        def g(s, r):
            v = np.zeros(len(s))
            ok = (s >= 0) & (r >= 0)
            v[ok] = phi_el[s[ok], r[ok]]
            return v
        return g(self.A, self.Mi) - g(self.A, self.Ni) - g(self.B, self.Mi) + g(self.B, self.Ni)

    def run(self, rho_blocks: np.ndarray, jacobian: bool = False):
        """rho_a (ve istenirse J = d ln rho_a / d ln rho_blok) döndürür."""
        m = self.mesh
        sig_b = 1.0 / rho_blocks
        sig_t = sig_b[m.tri_block]
        npair = len(self.pairs)
        I, Mm = self.pairs[:, 0], self.pairs[:, 1]

        phi = np.zeros((self.n_el, self.n_el))
        Spair = np.zeros((self.model.nblocks, npair)) if jacobian else None
        for ik in range(len(self.k)):
            U = self._solve_k(ik, sig_t)            # (n, n_el)
            phi += self.w[ik] * U[self.el_nodes, :]
            if jacobian:
                Spair += self.w[ik] * self._block_products(ik, U)
        V = self._voltages(phi)
        if self._V0 is None:
            raise RuntimeError(tr("Önce homojen referans hesaplanmalı (calibrate)."))
        rho_a = self.rho0 * V / self._V0
        if not jacobian:
            return rho_a, None
        # d phi_AM / d sigma_t = -2 sum_k w_k U_M^T Ke U_A ; d/d ln rho_b = -sigma_b * sum_{t in b}
        dphi = 2.0 * Spair * sig_b[:, None]                    # d phi / d ln rho_b
        dV = (self.T @ dphi.T)                                 # (ndata, nb)
        J = dV / V[:, None]
        return rho_a, J

    def calibrate(self, rho0: float = 1.0):
        """Homojen modelin sayısal potansiyelleri (sayısal geometrik faktör)."""
        self.rho0 = 1.0
        self._V0 = 1.0
        rho_h = np.ones(self.model.nblocks)
        # _V0=1 iken run() V'yi döndürür
        V, _ = self.run(rho_h)
        self._V0 = V
        self.rho0 = 1.0
        self._Vratio_check = V

    def k_numeric(self) -> np.ndarray:
        """Sayısal geometrik faktör (ρa = K·V/I)."""
        return 1.0 / self._V0
