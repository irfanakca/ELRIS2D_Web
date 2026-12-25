"""Akıllı ölçüm (deneysel): ölçüm sırasında her okumayı önceden tahmin edip
hatalı okumaları yakalar.

Yöntem
  1. Fiziksel tahmin: o ana kadar kabul edilen ölçümlerden birkaç adımlık
     düzgünlük kısıtlı Gauss-Newton ters çözümüyle güncellenen modelin FEM
     düz çözümü (fwd.Forward). Ilk ölçümlerde homojen yarı-uzay (ortanca değer).
  2. ML düzeltmesi: fiziksel tahminin kalan hatasını ölçüm geometrisinden
     (orta nokta, ortanca derinlik, geometrik faktör, AB/MN açıklıkları)
     öğrenen küçük bir MLP (saf NumPy). Yalnızca ayrılmış doğrulama verisinde
     fiziksel tahmini en az `ml_min_gain` oranında iyileştiriyorsa kullanılır.
  3. Karar: okuma ile tahmin arasındaki fark, son kabul edilen ölçümlerin
     gürbüz (MAD) saçılımına göre belirlenen eşiği aşarsa ölçüm tekrarlanır.
     Iki okuma birbirini tutunca durulur. Tutan okumalar tahminden hâlâ uzaksa
     değer gerçek yapı kabul edilir ve olduğu gibi bırakılır ("confirmed");
     modele doğru düzeltilmez. Hiçbir okuma birbirini tutmazsa ortanca alınır
     ve ölçüm "unstable" olarak işaretlenir.
  4. Kontak direnci: sınırı aşan elektrotları kullanan ölçümler "contact"
     olarak işaretlenir ve modele katılmaz.

Karşılaştırmalar log10(görünür özdirenç) biriminde yapılır.

Örnek (cihaz yerine benzetim):

    from elris2d_web.core.datfile import read_dat
    from elris2d_web.core.smart import SmartAcquisition, simulated_device

    s = read_dat("samples/02_ERT_0174.dat")
    cihaz = simulated_device(s.rho, noise=0.01, outlier_rate=0.05)
    sonuc = SmartAcquisition(s, cihaz).run()
    print(sonuc.summary())
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from scipy.linalg import LinAlgError, cho_factor, cho_solve, solve

from .datfile import Survey, geometric_factor, median_depth
from .fwd import Forward, make_model
from .inversion import roughness

STATUSES = ("warmup", "ok", "repeated", "confirmed", "unstable", "contact")


@dataclass
class SmartOptions:
    threshold_k: float = 4.0        # eşik = k × gürbüz saçılım (1.4826·MAD)
    min_threshold: float = 0.02     # log10; ≈ %5
    max_threshold: float = 0.30     # log10; ≈ ×2
    max_repeat: int = 3             # bir ölçümde en fazla ek okuma
    agree_tol: float = 0.01         # iki okuma bu kadar yakınsa tutarlı (log10; ≈ %2.3)
    warmup: int = 10                # bu kadar kabulden önce karar verilmez
    update_every: int = 0           # her N kabulde model yenilenir (0: otomatik, max(10, n/30))
    inv_iter: int = 3               # her yenilemede Gauss-Newton adımı
    damping: float = 0.16
    damping_min: float = 0.015
    use_ml: bool = True
    ml_min_data: int = 40
    ml_min_gain: float = 0.10       # doğrulama hatasında en az %10 iyileşme
    ml_hidden: tuple = (16, 16)
    ml_epochs: int = 300
    ml_lr: float = 0.01
    ml_l2: float = 1e-3
    contact_limit: float = 5000.0   # Ohm
    seed: int = 0


# ---------------------------------------------------------------- MLP

class MLP:
    """Küçük tam bağlı ağ (tanh), Adam ile mini-yığın eğitim, L2 düzenleme.

    Girdi ve çıktı istatistikleri `fit` sırasında bir kez hesaplanıp saklanır;
    eğitim ve tahmin aynı ölçeklemeyi kullanır.
    """

    def __init__(self, n_in: int, hidden=(16, 16), l2: float = 1e-3, seed: int = 0):
        self.rng = np.random.default_rng(seed)
        sizes = [n_in, *hidden, 1]
        self.W = [self.rng.normal(0, np.sqrt(1.0 / a), (a, b)) for a, b in zip(sizes[:-1], sizes[1:])]
        self.b = [np.zeros(b) for b in sizes[1:]]
        self.l2 = l2
        self.x_mu = np.zeros(n_in)
        self.x_sd = np.ones(n_in)
        self.y_mu, self.y_sd = 0.0, 1.0

    @property
    def n_params(self) -> int:
        return sum(w.size + b.size for w, b in zip(self.W, self.b))

    def _forward(self, xn):
        acts = [xn]
        h = xn
        for i, (w, b) in enumerate(zip(self.W, self.b)):
            z = h @ w + b
            h = np.tanh(z) if i < len(self.W) - 1 else z
            acts.append(h)
        return acts

    def loss_and_grads(self, xn, yn):
        """Ortalama kare hata + L2 ve tüm katmanların gradyanı (güncelleme öncesi ağırlıklarla)."""
        acts = self._forward(xn)
        n = len(xn)
        err = acts[-1] - yn
        loss = float(np.mean(err ** 2)) + self.l2 * sum(float(np.sum(w ** 2)) for w in self.W)
        d = 2.0 * err / n
        gW, gb = [None] * len(self.W), [None] * len(self.W)
        for i in range(len(self.W) - 1, -1, -1):
            gW[i] = acts[i].T @ d + 2.0 * self.l2 * self.W[i]
            gb[i] = d.sum(axis=0)
            if i > 0:
                d = (d @ self.W[i].T) * (1.0 - acts[i] ** 2)
        return loss, gW, gb

    def fit(self, X, y, epochs=300, lr=0.01, batch=32, val_frac=0.15):
        X = np.asarray(X, float)
        y = np.asarray(y, float).reshape(-1, 1)
        self.x_mu = X.mean(axis=0)
        self.x_sd = np.where(X.std(axis=0) > 1e-12, X.std(axis=0), 1.0)
        self.y_mu = float(y.mean())
        self.y_sd = float(y.std()) if y.std() > 1e-12 else 1.0
        xn = (X - self.x_mu) / self.x_sd
        yn = (y - self.y_mu) / self.y_sd
        # erken durdurma için iç doğrulama
        idx = self.rng.permutation(len(xn))
        nv = int(len(xn) * val_frac) if len(xn) >= 20 else 0
        va, tr = idx[:nv], idx[nv:]
        mW = [np.zeros_like(w) for w in self.W]; vW = [np.zeros_like(w) for w in self.W]
        mb = [np.zeros_like(b) for b in self.b]; vb = [np.zeros_like(b) for b in self.b]
        b1, b2, eps, t = 0.9, 0.999, 1e-8, 0
        best = (np.inf, None)
        for _ in range(epochs):
            perm = self.rng.permutation(tr)
            for s in range(0, len(perm), batch):
                j = perm[s:s + batch]
                _, gW, gb = self.loss_and_grads(xn[j], yn[j])
                t += 1
                for k in range(len(self.W)):
                    for p, g, m, v in ((self.W, gW, mW, vW), (self.b, gb, mb, vb)):
                        m[k] = b1 * m[k] + (1 - b1) * g[k]
                        v[k] = b2 * v[k] + (1 - b2) * g[k] ** 2
                        p[k] = p[k] - lr * (m[k] / (1 - b1 ** t)) / (np.sqrt(v[k] / (1 - b2 ** t)) + eps)
            if nv:
                vl = float(np.mean((self._forward(xn[va])[-1] - yn[va]) ** 2))
                if vl < best[0]:
                    best = (vl, ([w.copy() for w in self.W], [b.copy() for b in self.b]))
        if best[1] is not None:
            self.W, self.b = best[1]
        return self

    def predict(self, X) -> np.ndarray:
        xn = (np.atleast_2d(np.asarray(X, float)) - self.x_mu) / self.x_sd
        return self._forward(xn)[-1][:, 0] * self.y_sd + self.y_mu


# ---------------------------------------------------------------- yardımcılar

def geometry_features(s: Survey) -> np.ndarray:
    """Ölçüm başına geometri özellikleri: orta nokta, log10 ortanca derinlik,
    log10 |k|, log10 |AB|, log10 |MN| (uzak elektrot: en büyük açıklığın 10 katı)."""
    def span(p, q):
        d = np.abs(p - q)
        big = np.nanmax(d) * 10 if np.any(~np.isnan(d)) else 1.0
        return np.log10(np.maximum(np.where(np.isnan(d), big, d), 1e-6))
    k = np.abs(geometric_factor(s))
    k = np.where(np.isfinite(k), k, np.nanmax(k[np.isfinite(k)]) if np.any(np.isfinite(k)) else 1.0)
    return np.column_stack([s.midpoints(), np.log10(np.maximum(median_depth(s), 1e-6)),
                            np.log10(np.maximum(k, 1e-6)), span(s.ax, s.bx), span(s.mx, s.nx)])


def bad_contacts(contact: dict | None, limit: float) -> set:
    """Kontak direnci sınırı aşan (ya da ölçülemeyen) elektrotların x konumları."""
    if not contact:
        return set()
    return {round(float(x), 6) for x, r in contact.items()
            if r is None or not np.isfinite(r) or r > limit}


def simulated_device(true_rho, noise: float = 0.01, outlier_rate: float = 0.0,
                     outlier_factor=(2.0, 5.0), persistent: dict | None = None, seed: int = 0):
    """Benzetim cihazı: measure(i) -> görünür özdirenç.

    noise: göreli gürültü; outlier_rate: ilk okuması bozuk (geçici sıçrama) ölçüm oranı;
    persistent: {i: çarpan} her okumada aynı sapmayı veren ölçümler (gerçek yapıyı taklit eder).
    `outliers` özniteliği bozuk ölçümlerin indekslerini tutar.
    """
    rng = np.random.default_rng(seed)
    true_rho = np.asarray(true_rho, float)
    n = len(true_rho)
    outliers = set(np.flatnonzero(rng.random(n) < outlier_rate).tolist())
    factors = {i: rng.uniform(*outlier_factor) ** rng.choice([-1, 1]) for i in outliers}
    count = np.zeros(n, int)
    persistent = persistent or {}

    def measure(i: int) -> float:
        count[i] += 1
        v = true_rho[i] * persistent.get(i, 1.0) * np.exp(rng.normal(0, noise))
        if i in factors and count[i] == 1:
            v *= factors[i]
        return float(v)

    measure.outliers = outliers
    return measure


# ---------------------------------------------------------------- fiziksel tahmin

class _Physics:
    """Kabul edilen ölçümlere kısa Gauss-Newton ile uyan modelin düz çözümü."""

    def __init__(self, survey: Survey, opts: SmartOptions):
        self.o = opts
        self.model = make_model(survey)
        self.fwd = Forward(survey, self.model)
        self.fwd.calibrate()
        C, cw, _ = roughness(self.model, 1.0, 1.05)
        self.F = (C.T @ C.multiply(cw[:, None])).toarray()
        self.m = None           # ln(rho) bloklar
        self.pred = None        # ln(rho_a), tüm ölçümler
        self.lam = opts.damping

    def fit(self, idx: np.ndarray, d: np.ndarray):
        """idx: kabul edilen ölçümler, d: ln(rho_a)."""
        ilk = self.m is None
        if ilk:
            self.m = np.full(self.model.nblocks, float(np.median(d)))
        m = self.m
        f, J = self.fwd.run(np.exp(m), jacobian=True)
        for _ in range(self.o.inv_iter * (2 if ilk else 1)):
            r = d - np.log(f[idx])
            Ji = J[idx]
            A = Ji.T @ Ji + self.lam * self.F
            g = Ji.T @ r
            try:
                dm = cho_solve(cho_factor(A, check_finite=False), g, check_finite=False)
            except LinAlgError:
                dm = solve(A + 1e-8 * np.trace(A) / len(A) * np.eye(len(A)), g)
            phi = float(np.sum(r ** 2))
            for step in (1.0, 0.5, 0.25):
                m_new = np.clip(m + step * dm, np.log(1e-2), np.log(1e7))
                f_new, J_new = self.fwd.run(np.exp(m_new), jacobian=True)
                if float(np.sum((d - np.log(f_new[idx])) ** 2)) < phi:
                    m, f, J = m_new, f_new, J_new
                    break
            else:
                break
            self.lam = max(self.lam * 0.6, self.o.damping_min)
        self.m = m
        self.pred = np.log(f)


# ---------------------------------------------------------------- akıllı ölçüm

@dataclass
class AcquisitionResult:
    rho: np.ndarray                 # kabul edilen değerler (Ohm.m)
    predicted: np.ndarray           # okuma öncesi tahmin (Ohm.m; ısınmada nan)
    threshold: np.ndarray           # kullanılan eşik (log10; ısınmada nan)
    status: list                    # STATUSES
    repeats: np.ndarray             # ek okuma sayısı
    readings: list                  # her ölçümün tüm okumaları
    ml_active: bool = False
    ml_gain: float = 0.0            # ML'nin doğrulama hatasındaki göreli iyileşmesi
    time: float = 0.0
    model_rho: np.ndarray | None = field(default=None, repr=False)

    def summary(self) -> dict:
        sayim = {k: self.status.count(k) for k in STATUSES}
        ok = ~np.isnan(self.predicted)
        err = np.abs(np.log10(self.rho[ok]) - np.log10(self.predicted[ok]))
        return {"n": len(self.rho), **sayim, "extra_readings": int(self.repeats.sum()),
                "median_pred_error_log10": float(np.median(err)) if err.size else None,
                "ml_active": self.ml_active, "ml_gain": round(self.ml_gain, 3), "time_s": round(self.time, 2)}


class SmartAcquisition:
    """Ölçüm döngüsü.

    measure(i) cihazdan i. ölçümü okur (Ohm.m). contact: {elektrot_x: Ohm}
    ölçüm öncesi kontak direnci okumaları (isteğe bağlı).
    """

    def __init__(self, survey: Survey, measure: Callable[[int], float],
                 opts: SmartOptions | None = None, contact: dict | None = None):
        self.s = survey
        self.measure = measure
        self.o = opts or SmartOptions()
        self.phys = _Physics(survey, self.o)
        self.X = geometry_features(survey)
        self.ml = None
        self.ml_gain = 0.0
        bad = bad_contacts(contact, self.o.contact_limit)
        el = np.round(np.column_stack([survey.ax, survey.bx, survey.mx, survey.nx]), 6)
        self.contact_bad = np.array([any(x in bad for x in row if np.isfinite(x)) for row in el])
        n = survey.n
        self.every = self.o.update_every or max(10, n // 30)
        # komşu düzeltmesi: aynı derinlik seviyesindeki en yakın kabul edilmiş ölçüm
        self.level = np.round(self.X[:, 1], 2)          # log10 ortanca derinlik
        ex = np.unique(np.round(survey.electrodes()[:, 0], 6))
        self.near = 3.0 * (float(np.min(np.diff(ex))) if len(ex) > 1 else 1.0)
        self.acc_log = np.full(n, np.nan)                # kabul edilen değerler (log10)

    # ----- tahmin

    def _base(self, i: int, acc_vals: list) -> float:
        if self.phys.pred is None:
            p = float(np.median(acc_vals))
        else:
            p = self.phys.pred[i] / np.log(10)
        if self.ml is not None:
            p += float(self.ml.predict(self.X[i])[0])
        return p

    def _predict(self, i: int, acc_vals: list) -> float:
        """Taban tahmin + aynı seviyedeki en yakın kabul edilmiş ölçümün taban tahmin hatası
        (modelin hatası uzayda süreklidir; seviye geçişindeki dış değerlemeyi düzeltir)."""
        p = self._base(i, acc_vals)
        aday = np.flatnonzero((self.level == self.level[i]) & ~np.isnan(self.acc_log))
        if aday.size:
            d = np.abs(self.X[aday, 0] - self.X[i, 0])
            j = aday[np.argmin(d)]
            if d.min() <= self.near:
                p += self.acc_log[j] - self._base(j, acc_vals)
        return p

    def _threshold(self, resid: list) -> float:
        o = self.o
        r = np.asarray(resid[-50:])
        if len(r) < 8:
            return o.max_threshold / 2
        mad = 1.4826 * np.median(np.abs(r - np.median(r)))
        return float(np.clip(o.threshold_k * mad, o.min_threshold, o.max_threshold))

    def _update(self, acc_idx: list, acc_vals: list):
        o = self.o
        idx = np.asarray(acc_idx)
        d10 = np.asarray(acc_vals)
        self.phys.fit(idx, d10 * np.log(10))
        self.ml = None
        if not o.use_ml or len(idx) < o.ml_min_data:
            return
        res = d10 - self.phys.pred[idx] / np.log(10)
        rng = np.random.default_rng(o.seed + len(idx))
        perm = rng.permutation(len(idx))
        nv = max(len(idx) // 5, 8)
        va, tr = perm[:nv], perm[nv:]
        net = MLP(self.X.shape[1], o.ml_hidden, o.ml_l2, o.seed).fit(self.X[idx[tr]], res[tr], o.ml_epochs, o.ml_lr)
        base = float(np.mean(np.abs(res[va])))
        with_ml = float(np.mean(np.abs(res[va] - net.predict(self.X[idx[va]]))))
        self.ml_gain = 1.0 - with_ml / base if base > 0 else 0.0
        if self.ml_gain >= o.ml_min_gain:
            self.ml = MLP(self.X.shape[1], o.ml_hidden, o.ml_l2, o.seed).fit(self.X[idx], res, o.ml_epochs, o.ml_lr)

    # ----- karar

    def _decide(self, i: int, first: float, p: float, thr: float):
        o = self.o
        reads = [first]
        if abs(np.log10(first) - p) <= thr:
            return first, "ok", reads
        L = [np.log10(first)]
        group = None
        for _ in range(o.max_repeat):
            v = self.measure(i)
            reads.append(v)
            L.append(np.log10(v))
            group = [x for x in L if abs(x - L[-1]) <= o.agree_tol]
            if len(group) >= 2:
                break
            group = None
        if group is None:
            return float(10 ** np.median(L)), "unstable", reads
        val = float(np.median(group))
        return float(10 ** val), ("repeated" if abs(val - p) <= thr else "confirmed"), reads

    def run(self, callback: Callable | None = None) -> AcquisitionResult:
        t0 = time.time()
        n = self.s.n
        rho = np.full(n, np.nan)
        pred = np.full(n, np.nan)
        thr_all = np.full(n, np.nan)
        status, readings = [""] * n, [None] * n
        repeats = np.zeros(n, int)
        acc_idx, acc_vals, resid = [], [], []
        since = 0
        for i in range(n):
            first = self.measure(i)
            if self.contact_bad[i]:
                rho[i], status[i], readings[i] = first, "contact", [first]
            elif len(acc_idx) < self.o.warmup:
                rho[i], status[i], readings[i] = first, "warmup", [first]
            else:
                p = self._predict(i, acc_vals)
                thr = self._threshold(resid)
                val, st, reads = self._decide(i, first, p, thr)
                rho[i], status[i], readings[i] = val, st, reads
                pred[i], thr_all[i] = 10 ** p, thr
                repeats[i] = len(reads) - 1
                if st != "unstable":
                    resid.append(np.log10(val) - p)
            if status[i] not in ("contact", "unstable"):
                acc_idx.append(i)
                acc_vals.append(float(np.log10(rho[i])))
                self.acc_log[i] = acc_vals[-1]
                since += 1
                ilk = self.phys.pred is None and len(acc_idx) == self.o.warmup
                if ilk or (self.phys.pred is not None and since >= self.every):
                    self._update(acc_idx, acc_vals)
                    since = 0
                    del resid[:-20]     # eski tahmincinin hataları eşiği şişirmesin
            if callback:
                callback(i, float(rho[i]), None if np.isnan(pred[i]) else float(pred[i]), status[i])
        return AcquisitionResult(rho, pred, thr_all, status, repeats, readings,
                                 ml_active=self.ml is not None, ml_gain=self.ml_gain,
                                 time=time.time() - t0,
                                 model_rho=None if self.phys.m is None else np.exp(self.phys.m))
