"""Ters çözüm öncesi veri denetimi: şüpheli ölçüler ve elektrotlar.

Yalnızca öneri üretir; hiçbir veriyi kendisi çıkarmaz. Komşulardan sapma her zaman ölçü hatası demek değildir
(yanal süreksizlikler de sapma üretir), bu yüzden karar kullanıcınındır.
"""
from __future__ import annotations

import numpy as np

from .datfile import Survey, geometric_factor, median_depth

# eşikler; None verilen denetim yapılmaz
DEFAULTS = {
    "neg": True,        # sıfır / negatif görünür özdirenç
    "dev": 40.0,        # aynı seviyedeki komşulardan sapma, %
    "k": 2000.0,        # geometrik faktör / elektrot aralığı
    "rep": 10.0,        # aynı ölçünün tekrarları arasındaki fark, %
    "snr": 20.0,        # dB, altı şüpheli
    "err": 5.0,         # ölçü hatası (STD ya da STD_SNR), %
    "dv": 0.5,          # |dV|, mV, altı şüpheli
    "i": 5.0,           # akım, mA, altı şüpheli
    "rc": 5000.0,       # akım devresi direnci, ohm
}
CERES_KEYS = ("snr", "err", "dv", "i", "rc")
BAD_RATIO, BAD_MIN = 0.5, 3      # elektrot: şüpheli oranı ve en az şüpheli veri sayısı


def _canonical(s: Survey) -> np.ndarray:
    """A-B ve M-N sırasından bağımsız geometri (uzak elektrot NaN, sona)."""
    return np.column_stack([np.sort(np.column_stack([s.ax, s.bx]), 1), np.sort(np.column_stack([s.mx, s.nx]), 1)])


def _groups(a: np.ndarray, tol: float) -> np.ndarray:
    q = np.where(np.isfinite(a), np.round(a / tol), 1e12)
    return np.unique(q, axis=0, return_inverse=True)[1].ravel()


def _label(rel: np.ndarray, unit: float):
    """Seviyenin (a, n) değerleri; bilinen bir dizilime uymuyorsa None. ``rel``: A, B, M, N (en küçüğe göre)."""
    a1, b1, m, n = rel
    mn = n - m if np.isfinite(n) else np.nan
    if np.isfinite(b1) and np.isfinite(mn):
        ab = b1 - a1
        if a1 < m and n < b1:                                            # A M N B (Wenner, Schlumberger)
            return (mn, (m - a1) / mn) if abs((m - a1) - (b1 - n)) < 1e-3 * unit else None
        gap = m - b1 if m >= b1 else a1 - n
        return (ab, gap / ab) if abs(ab - mn) < 1e-3 * unit and gap > 0 else None      # dipol-dipol
    if np.isfinite(mn):                                                  # pol-dipol
        gap = m - a1 if m >= a1 else a1 - n
        return (mn, gap / mn) if gap > 0 else None
    return (abs(m - a1), 1.0)                                            # pol-pol


def levels(s: Survey):
    """Aynı dizilim ölçüsündeki (aynı a ve n) veriler: [{a, n, side, z, idx}], derinliğe göre sıralı.
    ``idx`` x'e göre sıralıdır; ``side``: pol-dipolde -1 = akım elektrodu sağda."""
    p = _canonical(s)
    rel = p - np.nanmin(p, axis=1)[:, None]
    g = _groups(rel, 0.02 * s.unit)
    x, z = s.midpoints(), median_depth(s)
    out = []
    for q in range(g.max() + 1):
        idx = np.where(g == q)[0]
        r = rel[idx[0]]
        an = _label(r, s.unit)
        out.append({"a": None if an is None else round(float(an[0]), 3), "n": None if an is None else round(float(an[1]), 3),
                    "side": -1 if np.isnan(r[1]) and r[0] > r[2] else 1, "z": float(np.median(z[idx])),
                    "idx": idx[np.argsort(x[idx], kind="stable")]})
    out.sort(key=lambda v: (round(v["z"], 6), -v["side"]))
    return out


def _residuals(x, y, good, unit):
    """Her noktanın, ``good`` komşularından beklenen değerden farkı (logaritmik); kestirilemiyorsa NaN."""
    r = np.full(len(x), np.nan)
    gi = np.where(good)[0]
    for i in range(len(x)):
        if not np.isfinite(y[i]):
            continue
        d = x[gi] - x[i]
        left, right = gi[d < -1e-6 * unit], gi[d > 1e-6 * unit]          # aynı yerdeki tekrarlar komşu sayılmaz
        if len(left) and len(right):
            a, b = left[-1], right[0]
            r[i] = y[i] - (y[a] + (y[b] - y[a]) * (x[i] - x[a]) / (x[b] - x[a]))
        elif len(left) >= 2:
            r[i] = y[i] - np.mean(y[left[-2:]])
        elif len(right) >= 2:
            r[i] = y[i] - np.mean(y[right[:2]])
    return r


def neighbour_deviation(s: Survey, lev, use, limit):
    """Aynı seviyedeki iki komşudan doğrusal beklenen değere göre sapma (%) ve ``limit``i aşanlar.

    En çok sapan veri önce işaretlenir ve komşuluktan çıkarılır; böylece tek bir sıçrama, iki yanındaki sağlam
    verileri şüpheli göstermez. Dörtten az verili seviyede sapma hesaplanmaz."""
    x = s.midpoints()
    with np.errstate(invalid="ignore", divide="ignore"):
        y = np.where(s.rho > 0, np.log(np.abs(s.rho)), np.nan)
    dev, bad = np.full(s.n, np.nan), np.zeros(s.n, bool)
    lim = np.inf if limit is None else np.log1p(limit / 100.0)
    for v in lev:
        idx = v["idx"]
        good = use[idx] & np.isfinite(y[idx])
        if good.sum() < 4:
            continue
        while True:
            r = _residuals(x[idx], y[idx], good, s.unit)
            q = np.where(good & np.isfinite(r), np.abs(r), -1.0)
            j = int(np.argmax(q))
            if q[j] <= lim or good.sum() <= 3:
                break
            good[j], bad[idx[j]] = False, True
        dev[idx] = np.sign(r) * np.expm1(np.minimum(np.abs(r), 20.0)) * 100.0
    return dev, bad


def _repeats(s: Survey, use, dev, err, limit):
    """Aynı elektrotlarla yinelenmiş ama değeri tutmayan ölçüler: her gruptan en güvenilir olan kalır."""
    bad, diff = np.zeros(s.n, bool), np.full(s.n, np.nan)
    g = _groups(_canonical(s), 1e-3 * s.unit)
    for q in np.where(np.bincount(g) > 1)[0]:
        idx = np.where((g == q) & use & (s.rho > 0))[0]
        if len(idx) < 2:
            continue
        spread = 100.0 * (s.rho[idx].max() / s.rho[idx].min() - 1.0)
        diff[idx] = spread
        if limit is not None and spread > limit:
            key = next((np.abs(k[idx]) for k in (err, dev) if k is not None and np.all(np.isfinite(k[idx]))), None)
            best = int(np.argmin(key)) if key is not None else 0
            bad[np.delete(idx, best)] = True
    return bad, diff


def electrode_stats(s: Survey, use, sus, rc=None):
    """Elektrot başına veri ve şüpheli veri sayısı (akım / gerilim elektrodu olarak ayrı) ve hatalı görünen elektrotlar.

    Bir ölçünün şüphesi bütün elektrotlarına yazılır; suçu yanındakilere yüklememek için en yüksek oranlı elektrot
    seçilir, onun ölçüleri çıkarılır ve oranlar yeniden hesaplanır."""
    el = s.electrodes()[:, 0]
    tol = 1e-4 * s.unit
    hit = lambda col: np.abs(col[:, None] - el[None, :]) < tol
    cur, pot = hit(s.ax) | hit(s.bx), hit(s.mx) | hit(s.nx)
    count = lambda m, w: (m & w[:, None]).sum(0)
    out = {"x": el, "nc": count(cur, use), "np": count(pot, use), "sc": count(cur, sus), "sp": count(pot, sus),
           "rc": np.full(len(el), np.nan)}
    if rc is not None:
        for e in range(len(el)):
            v = rc[cur[:, e] & np.isfinite(rc)]
            if len(v):
                out["rc"][e] = np.median(v)
    left, bad = use.copy(), []
    while len(bad) < len(el):
        best = (0.0, 0, -1, "")
        for m, role in ((cur, "c"), (pot, "p")):
            n, k = count(m, left), count(m, sus & left)
            ratio = np.where((k >= BAD_MIN), k / np.maximum(n, 1), 0.0)
            e = int(np.lexsort((k, ratio))[-1])
            best = max(best, (float(ratio[e]), int(k[e]), e, role))
        if best[0] < BAD_RATIO:
            break
        bad.append({"e": best[2], "role": best[3], "ratio": best[0], "n": best[1]})
        left &= ~(cur if best[3] == "c" else pot)[:, best[2]]
    out["bad"] = bad
    return out


def check(s: Survey, report=None, removed=(), limits=None) -> dict:
    """Bütün denetimler. ``limits``: DEFAULTS'taki eşikler (None: o denetim kapalı). ``removed``: çıkarılmış veriler;
    bunlar önerilmez ve komşu olarak kullanılmaz."""
    lim = {**DEFAULTS, **{k: v for k, v in (limits or {}).items() if k in DEFAULTS}}
    use = np.ones(s.n, bool)
    use[[int(i) for i in removed]] = False
    lev = levels(s)
    dev, dev_bad = neighbour_deviation(s, lev, use, lim["dev"])
    val = report.values if report else {}
    err = report.err if report else None
    k = np.abs(geometric_factor(s)) / s.unit
    rep_bad, rep = _repeats(s, use, dev, err, lim["rep"])
    f = {"neg": ~(s.rho > 0) if lim["neg"] else np.zeros(s.n, bool), "dev": dev_bad, "rep": rep_bad,
         "k": k > lim["k"] if lim["k"] is not None else np.zeros(s.n, bool)}
    if report:
        with np.errstate(invalid="ignore"):
            for key, v, below in (("snr", val["snr"], True), ("err", err, False), ("dv", np.abs(val["dv"]), True),
                                  ("i", np.abs(val["i"]), True), ("rc", val["rc"], False)):
                t = lim[key]
                f[key] = np.zeros(s.n, bool) if t is None else (v < t if below else v > t)
    flags = {key: np.where(m & use)[0] for key, m in f.items()}
    sus = np.zeros(s.n, bool)
    for idx in flags.values():
        sus[idx] = True
    return {"levels": lev, "dev": dev, "k": k, "rep": rep, "flags": flags, "suspect": np.where(sus)[0],
            "electrodes": electrode_stats(s, use, sus, val.get("rc")), "limits": lim}
