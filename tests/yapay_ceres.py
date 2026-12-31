"""Yapay CERES örnekleri: bilerek bozulmuş veri ve yüksek temas dirençli elektrotlar.

Bunlar ölçüm DEĞİLDİR; değerler bilinen bir modelden hesaplanır ve raporlarında "SYNTHETIC" yazar. Hangi ölçünün
bozulduğu bilindiği için veri denetiminin neyi yakaladığı sayılabilir (tests/test_core.py).

    python tests/yapay_ceres.py samples      # örnek dosyaları yeniden üretir
"""
from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from elris2d_web.core.datfile import geometric_factor, read_dat          # noqa: E402
from elris2d_web.core.fwd import Forward, make_model                     # noqa: E402

N_EL, N_MAX = 36, 9
NOISE_MV = 0.02          # gerilim ölçüsünün mutlak gürültüsü
I_MAX, V_MAX = 50.0, 400.0      # mA, V: temas direnci yüksekse akım V_MAX / RC ile sınırlı

HEAD = (" No   C1  C2  P1  P2    n     a        k     dV(mV)    SP(mV)    I(mA)   Vout(V)    ρa(Ωm)     SNR    STD"
        "  STD_SNR    Pow      RC")


def _write_dat(path, quads, rho, title):
    with open(path, "w", encoding="latin-1", newline="\n") as fh:
        fh.write(f"{title}\n    1.00000\n11\n6\nType of resistivity data (1=resistance,0=resistivity)\n0\n{len(quads)}\n1\n0\n")
        for (c, p1, p2), r in zip(quads, rho):
            fh.write(f"3 {c - 1:10.3f}      0.000 {p1 - 1:10.3f}      0.000 {p2 - 1:10.3f}      0.000 {r:11.4f} \n")
        fh.write("0\n0\n0\n0\n0\n")


def make(path, bad_pot=(), rc_high=None, spikes=0, negative=0, repeats=0, stacks=False, seed=1):
    """``path`` (.dat) ve yanına .txt raporu yazar; bozulan ölçüleri türüne göre döndürür (0 tabanlı sıra)."""
    rng = np.random.default_rng(seed)
    quads = [(c, c + n, c + n + 1) for c in range(1, N_EL) for n in range(1, N_MAX + 1) if c + n + 1 <= N_EL]
    if repeats:
        quads += [quads[i] for i in rng.choice(len(quads), repeats, replace=False)]
    m = len(quads)
    _write_dat(path, quads, np.full(m, 100.0), "x")
    s = read_dat(str(path))
    # model: 60 ohm.m ortam, üstte iletken örtü, dirençli ve iletken birer blok
    grid = make_model(s)
    tops = np.concatenate([[0.0], grid.layer_depths[:-1]])[grid.blocks[:, 0].astype(int)]
    x = 0.5 * (grid.blocks[:, 3] + grid.blocks[:, 4])
    model = np.full(grid.nblocks, 60.0)
    model[tops < 0.45] = 45.0
    model[(x > 8) & (x < 13) & (tops > 0.9) & (tops < 3)] = 250.0
    model[(x > 22) & (x < 27) & (tops > 0.9) & (tops < 3)] = 15.0
    f = Forward(s, grid)
    f.calibrate()
    rho = f.run(np.exp(np.log(model)))[0]
    k = geometric_factor(s)

    c = np.array([q[0] for q in quads])
    pot = np.array([q[1:] for q in quads])
    rc = rng.uniform(250, 420, N_EL + 1)[c]
    for e, v in (rc_high or {}).items():
        rc[c == e] = v
    cur = np.minimum(I_MAX, V_MAX / rc * 1000.0) * rng.uniform(0.999, 1.0, m)
    dv = rho * cur / k
    noise = np.hypot(NOISE_MV, 0.0015 * np.abs(dv))
    poor = np.isin(pot, list(bad_pot)).any(1)                 # iyi değmeyen gerilim elektrodu: çok gürültülü
    noise = np.where(poor, np.hypot(noise, 0.3 * np.abs(dv)), noise)
    dv = dv + noise * rng.standard_normal(m)
    truth = {"poor": np.where(poor)[0], "rc": np.where(np.isin(c, list(rc_high or {})))[0]}
    free = rng.permutation(np.setdiff1d(np.arange(m - repeats), np.concatenate(list(truth.values()))))
    truth["spike"] = np.sort(free[:spikes])                   # cihazın fark etmediği sıçramalar: SNR'leri iyi
    dv[truth["spike"]] *= rng.choice([0.25, 0.4, 2.5, 4.0], spikes)
    truth["neg"] = np.sort(free[spikes:spikes + negative])
    dv[truth["neg"]] *= -1
    truth["rep"] = np.arange(m - repeats, m)
    dv[truth["rep"]] *= rng.choice([0.7, 1.4], repeats)
    rho = k * dv / cur
    _write_dat(path, quads, rho, os.path.splitext(os.path.basename(path))[0])

    snr = np.clip(20 * np.log10(np.abs(dv) / noise), 0, None)
    err = 100.0 * 10 ** (-snr / 20)
    vout = rc * cur / 1000.0
    rule = "=" * 129
    out = [rule, "CERES800 – ERT MEASUREMENT REPORT", rule, "",
           f"Survey ID            : {os.path.splitext(os.path.basename(path))[0]}",
           "Device               : SYNTHETIC DATA - NOT A MEASUREMENT (ELRIS2D_Web)", "Array Type           : Pol-Dipol",
           f"Electrode Count      : {N_EL}", "Electrode Spacing    : 1.0 m", "Current Form         : DC",
           f"Measured             : {m}", "", "-" * 129, HEAD, "-" * 129]
    for i, (a, p1, p2) in enumerate(quads):
        std = (f"{err[i]:7.2f}", " " * 9) if stacks and i % 3 else (" " * 7, f"{err[i]:9.2f}")
        out.append(f"{i + 1:3d} {a:4d}   0 {p1:3d} {p2:3d} {p1 - a:4d} {1:5.2f} {k[i]:8.3f} {dv[i]:10.3f} {rng.uniform(-150, 100):9.3f}"
                   f" {cur[i]:8.3f} {vout[i]:9.3f} {rho[i]:9.3f} {snr[i]:7.1f}{std[0]}{std[1]}{vout[i] * cur[i] / 1000:7.2f} {rc[i]:7.1f}")
    out.append("-" * 129)
    with open(os.path.splitext(path)[0] + ".txt", "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(out) + "\n")
    return truth, model


SAMPLES = {
    "06_YAPAY_bozuk_veri.dat": dict(bad_pot=(24,), spikes=12, negative=2, repeats=4, seed=6),
    "07_YAPAY_temas_direnci.dat": dict(rc_high={9: 160e3, 20: 400e3}, spikes=3, stacks=True, seed=7),
}

if __name__ == "__main__":
    for name, kw in SAMPLES.items():
        t, _ = make(os.path.join(sys.argv[1], name), **kw)
        print(name, {k: len(v) for k, v in t.items()})
