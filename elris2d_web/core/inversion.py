"""Düzgünlük kısıtlı Gauss-Newton ters çözüm (deGroot-Hedlin & Constable 1990,
Loke & Barker 1996) + IP (yüklenebilirlik) doğrusal ters çözümü.

Parametreler log(özdirenç), veri log(görünür özdirenç).

Güncelleme (L2):
    (J'Wd J + lam F) dm = J'Wd (d - f) - lam F (m - m_ref)*smooth_model
    F = ax Cx'Rx Cx + az Cz'Rz Cz      (Rx, Rz: L1 için IRLS ağırlıkları)
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict

import numpy as np
from scipy.linalg import cho_factor, cho_solve, LinAlgError, solve
from scipy.sparse import csr_matrix

from .datfile import Survey
from .fwd import Forward, ModelGrid, make_model, DENSITY_MIN, DENSITY_MAX
from .cells import roughness_poly
from .fastlapack import blas_threads


@dataclass
class InvOptions:
    max_iter: int = 7
    damping0: float = 0.16          # başlangıç sönüm katsayısı
    damping_min: float = 0.015      # en küçük sönüm katsayısı
    damping_decay: float = 0.4      # her iterasyonda çarpan
    depth_damping: float = 1.05     # derinlikle artış (katman başına)
    vh_ratio: float = 1.0           # düşey/yatay filtre oranı
    constraint: str = "perturbation"  # "perturbation" (model değişimi, klasik) | "model" (daha pürüzsüz model)
    data_norm: str = "L2"           # "L2" | "L1"
    model_norm: str = "L2"          # "L2" | "L1" (bloklu/keskin sınırlar)
    weighting: str = "none"         # veri ağırlığı: "none" (eşit) | "ceres" (ölçü hatasına göre; Survey.err gerekir)
    err_floor: float = 2.0          # ağırlıkta ölçü hatasına eklenen taban, % (ağ ve model hatası)
    l1_cutoff: float = 0.05         # veri için robust epsilon
    l1_cutoff_model: float = 0.02   # model için robust epsilon
    jacobian: str = "full"          # "full" | "quasi" (2 iterasyondan sonra Broyden)
    conv_rel: float = 5.0           # % RMS göreli değişim -> yakınsama
    line_search: bool = True
    rho_min: float | None = None
    rho_max: float | None = None
    # model ızgarası
    first_layer_factor: float = 0.5   # ilk katman kalınlığı = çarpan × elektrot aralığı (0.15–1)
    first_layer: float | None = None  # (isteğe bağlı) mutlak kalınlık, m; verilirse çarpanın yerine geçer
    layer_factor: float = 1.10
    depth_factor: float = 1.0
    half_width: bool = False
    nodes_per_spacing: int = 4
    max_block_ratio: float = 10.0
    trapezoid: bool = False         # False: model tüm katmanlarda ilk-son elektroda kadar tam genişlik
    cell_kind: str = "rect"         # model hücreleri: "rect" (bloklar) | "voronoi" | "triangle"
    density: float = 1.0            # model sıklığı: >1 daha küçük/çok hücre, <1 daha iri (0.5–4)


@dataclass
class IterResult:
    it: int
    rms: float
    lam: float
    rho: list
    rho_calc: list
    time: float
    step: float = 1.0
    wrms: float | None = None       # ağırlıklı RMS (yalnız ağırlıklı ters çözümde)


def rms_percent(d_obs, d_calc, w=None):
    r = np.log(d_obs) - np.log(d_calc)
    return 100.0 * np.sqrt(np.mean(r ** 2 if w is None else w * r ** 2))


def data_weights(err, floor: float):
    """Ölçü hatasından (%) veri ağırlıkları  w = 1/(err² + floor²), ortalaması 1.

    Taban hata, çok küçük cihaz hatalarının (ör. %0,1) çözüme egemen olmasını önler: ağ ve 2B model varsayımı
    zaten bundan büyük hata taşır. Hatası bilinmeyen veri, bilinenlerin ortanca hatasını alır."""
    e = np.asarray(err, float)
    ok = np.isfinite(e) & (e >= 0)
    if not ok.any():
        return None
    e = np.where(ok, e, np.median(e[ok]))
    w = 1.0 / (e ** 2 + max(float(floor or 0.0), 0.1) ** 2)
    return w / np.mean(w)


def roughness(model: ModelGrid, vh_ratio: float, depth_damping: float):
    """Cx, Cz fark operatörleri (seyrek) ve satır ağırlıkları."""
    rows, cols, vals, wts = [], [], [], []
    r = 0
    nl = len(model.layer_depths)
    # yatay
    for l in range(nl):
        c0, c1 = model.col_range[l]
        bi = model.block_index[l]
        for c in range(c0, c1):
            rows += [r, r]; cols += [bi[c], bi[c + 1]]; vals += [-1.0, 1.0]
            wts.append(1.0 * depth_damping ** l)
            r += 1
    nh = r
    # düşey
    seen = set()
    for l in range(nl - 1):
        b1, b2 = model.block_index[l], model.block_index[l + 1]
        for c in range(len(b1)):
            key = (b1[c], b2[c])
            if key in seen:
                continue
            seen.add(key)
            rows += [r, r]; cols += [b1[c], b2[c]]; vals += [-1.0, 1.0]
            wts.append(vh_ratio * depth_damping ** l)
            r += 1
    C = csr_matrix((vals, (rows, cols)), shape=(r, model.nblocks))
    return C, np.array(wts), nh


def _irls(v, eps):
    """L1 (robust) için IRLS ağırlıkları  w = 1/sqrt(v^2 + eps^2)
    (Ekblom normu, Loke vd. 2003), ortalaması 1'e normalize."""
    w = 1.0 / np.sqrt(v * v + eps * eps)
    return w / np.mean(w)


class Inversion:
    def __init__(self, survey: Survey, opts: InvOptions | None = None):
        self.s = survey
        self.o = opts or InvOptions()
        o = self.o
        self.model = make_model(survey, dict(first_layer=o.first_layer, first_layer_factor=o.first_layer_factor,
                                             layer_factor=o.layer_factor,
                                             depth_factor=o.depth_factor, half_width=o.half_width,
                                             max_block_ratio=o.max_block_ratio, trapezoid=o.trapezoid,
                                             cell_kind=o.cell_kind, density=o.density))
        # sık modelde hücreler FEM elemanlarından küçük kalmasın diye ağ da sıklaşır
        d = float(np.clip(o.density or 1.0, DENSITY_MIN, DENSITY_MAX))
        nps = int(o.nodes_per_spacing)
        if d > 1:
            nps = min(12, max(nps, int(np.ceil(nps * d))))
        self.fwd = Forward(survey, self.model, nodes_per_spacing=nps)
        self.fwd.calibrate()
        if self.model.cells is not None:
            self.C, self.cw, self.nh = roughness_poly(self.model.cells, self.model.layer_depths,
                                                      o.vh_ratio, o.depth_damping)
        else:
            self.C, self.cw, self.nh = roughness(self.model, o.vh_ratio, o.depth_damping)
        self.history: list[IterResult] = []
        self.J = None
        self.w = data_weights(survey.err, o.err_floor) if o.weighting == "ceres" and survey.err is not None else None
        self.cancelled = False

    # ---- yardımcılar
    def _clip(self, m):
        lo = np.log(self.o.rho_min) if self.o.rho_min else -np.inf
        hi = np.log(self.o.rho_max) if self.o.rho_max else np.inf
        return np.clip(m, lo, hi)

    def _fwd(self, m, jac=False):
        return self.fwd.run(np.exp(m), jacobian=jac)

    def run(self, callback=None):
        o, s = self.o, self.s
        d = np.log(s.rho)
        m0 = np.full(self.model.nblocks, np.mean(d))
        m = m0.copy()
        t0 = time.time()
        f, J = self._fwd(m, jac=True)
        w = self.w                                         # None: eşit ağırlık
        fit = lambda calc: rms_percent(s.rho, calc, w)     # adım ve yakınsama kararları bu ölçüyle
        show = lambda calc, q: dict(rms=q) if w is None else dict(rms=rms_percent(s.rho, calc), wrms=q)
        rms = fit(f)
        self.history = [IterResult(it=0, lam=o.damping0, rho=np.exp(m).tolist(), rho_calc=f.tolist(),
                                   time=time.time() - t0, **show(f, rms))]
        if callback:
            callback(self.history[-1])
        lam = o.damping0
        C, cw = self.C, self.cw
        for it in range(1, o.max_iter + 1):
            if self.cancelled:
                break
            ti = time.time()
            r = d - np.log(f)
            wd = np.ones_like(r) if o.data_norm == "L2" else _irls(r, o.l1_cutoff)
            if w is not None:
                wd = wd * w
                wd = wd / np.mean(wd)
            Cm = C @ m
            rw = cw.copy()
            if o.model_norm == "L1":
                rw = rw * _irls(Cm, o.l1_cutoff_model)
            F = (C.T @ (C.multiply(rw[:, None]))).tocsr()
            F.sum_duplicates()                                # yinelenen indeks olmasın
            F = F.tocoo()                                     # seyrek kalır
            JtW = J.T * wd
            A = JtW @ J
            A[F.row, F.col] += lam * F.data                   # yoğun matrise yerinde ekle
            g = JtW @ r
            if o.constraint == "model":
                g = g - lam * (F @ m)  # pürüzlülük modelin kendisine
            try:
                with blas_threads():
                    dm = cho_solve(cho_factor(A, overwrite_a=True, check_finite=False), g, check_finite=False)
            except LinAlgError:
                A = JtW @ J
                A[F.row, F.col] += lam * F.data
                dm = solve(A + 1e-8 * np.eye(len(A)) * np.trace(A) / len(A), g)
            # adım ve çizgi araması
            step = 1.0
            m_new = self._clip(m + dm)
            need_jac = o.jacobian == "full" or it < 2
            f_new, J_new = self._fwd(m_new, jac=need_jac)
            rms_new = fit(f_new)
            if o.line_search and rms_new > rms * (1 - 0.004):
                # parabolik çizgi araması: 0, 0.5, 1
                m_h = self._clip(m + 0.5 * dm)
                f_h, _ = self._fwd(m_h)
                rms_h = fit(f_h)
                y0, y1, y2 = rms, rms_h, rms_new
                den = (y0 - 2 * y1 + y2)
                a_opt = 0.5 * (3 * y0 - 4 * y1 + y2) / (2 * den) * 2 if den > 0 else 0.5
                a_opt = float(np.clip(a_opt, 0.1, 1.0))
                cand = [(rms_h, 0.5, m_h, f_h)]
                if abs(a_opt - 0.5) > 0.05 and abs(a_opt - 1.0) > 0.05:
                    m_a = self._clip(m + a_opt * dm)
                    f_a, _ = self._fwd(m_a)
                    cand.append((fit(f_a), a_opt, m_a, f_a))
                best = min(cand, key=lambda c: c[0])
                if best[0] < rms_new:
                    rms_new, step, m_new, f_new = best
                    J_new = None
            # Jacobian güncelle: tam (yeniden hesap) veya Broyden (quasi-Newton)
            if J_new is None:
                if need_jac:
                    f_new, J_new = self._fwd(m_new, jac=True)
                else:
                    J_new = self._broyden(J, m_new - m, f_new, f)
            m, f, J = m_new, f_new, J_new
            prev = rms
            rms = rms_new
            self.history.append(IterResult(it=it, lam=lam, rho=np.exp(m).tolist(), rho_calc=f.tolist(),
                                           time=time.time() - ti, step=step, **show(f, rms)))
            if callback:
                callback(self.history[-1])
            lam = max(o.damping_min, lam * o.damping_decay)
            if prev > 0 and (prev - rms) / prev * 100 < o.conv_rel and it >= 2:
                break
        self.J = J
        self.m = m
        self.f = f
        return self.history

    @staticmethod
    def _broyden(J, dm, f_new, f_old):
        dd = np.log(f_new) - np.log(f_old)
        nrm = dm @ dm
        if nrm <= 0:
            return J
        return J + np.outer(dd - J @ dm, dm) / nrm

    # ---- çıktılar
    def sensitivity(self):
        """Blok duyarlılığı: sum |J| (normalize), görsel maskeleme için."""
        J = self.J if self.J is not None else self._fwd(self.m, True)[1]
        s = np.sum(np.abs(J), axis=0)
        return s / s.max()

    def invert_ip(self, lam: float | None = None, positive: bool = True):
        """Yüklenebilirlik: ma ≈ J m (Seigel 1959; J = d ln ρa / d ln ρ, son özdirenç
        modelinden). Düzgünlük kısıtlı doğrusal ters çözüm + aktif küme pozitiflik."""
        if self.s.ip is None:
            return None
        lam = self.o.damping_min if lam is None else lam
        J = self.J
        ma = self.s.ip.astype(float)
        F = (self.C.T @ self.C.multiply(self.cw[:, None])).toarray()
        A = J.T @ J + lam * F
        A[np.diag_indices_from(A)] += 1e-10 * np.trace(A) / len(A)
        g = J.T @ ma
        mm = cho_solve(cho_factor(A), g)
        if positive and np.any(mm < 0):
            # aktif küme yöntemi: negatif blokları 0'a sabitle, kalanları yeniden çöz
            free = mm > 0
            for _ in range(20):
                idx = np.where(free)[0]
                sol = np.zeros_like(mm)
                if len(idx):
                    sol[idx] = cho_solve(cho_factor(A[np.ix_(idx, idx)]), g[idx])
                if np.all(sol[idx] >= 0):
                    mm = sol
                    break
                free &= sol > 0
                mm = np.maximum(sol, 0)
        calc = J @ mm
        rms = float(np.sqrt(np.mean((ma - calc) ** 2)))
        return mm, calc, rms
