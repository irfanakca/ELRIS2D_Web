"""Akıllı ölçüm (core/smart.py) testleri; veri dosyası gerektirmez.

    pytest -q tests/test_smart.py
"""
import dataclasses

import numpy as np
import pytest

from elris2d_web.core.datfile import read_dat
from elris2d_web.core.fwd import Forward, make_model
from elris2d_web.core.smart import (MLP, SmartAcquisition, SmartOptions, bad_contacts,
                                    simulated_device)


def write_wenner(path, n_el=25, a_max=6, rho=100.0):
    rows = []
    for a in range(1, a_max + 1):
        for i in range(n_el - 3 * a):
            rows.append((i + 1.5 * a, float(a), rho))
    with open(path, "w") as fh:
        fh.write("Sentetik Wenner\n1.0\n1\n%d\n1\n0\n" % len(rows))
        for x, a, r in rows:
            fh.write(f"{x:.2f} {a:.2f} {r:.3f}\n")
        fh.write("0\n0\n0\n0\n")


@pytest.fixture(scope="module")
def survey(tmp_path_factory):
    """İki katmanlı ortam + iletken blok; görünür özdirençler FEM ile."""
    p = tmp_path_factory.mktemp("veri") / "wenner.dat"
    write_wenner(p)
    s = read_dat(str(p))
    mg = make_model(s)
    f = Forward(s, mg)
    f.calibrate()
    b = mg.blocks
    xc, layer = 0.5 * (b[:, 3] + b[:, 4]), b[:, 0].astype(int)
    rho = np.where(layer >= 3, 300.0, 60.0)
    rho[(np.abs(xc - 12) < 2.5) & (layer >= 1) & (layer <= 3)] = 8.0
    ra, _ = f.run(rho)
    return dataclasses.replace(s, rho=ra)


# ---------------------------------------------------------------- MLP

def test_mlp_gradient_matches_finite_difference():
    rng = np.random.default_rng(1)
    net = MLP(3, (5, 4), l2=1e-2, seed=2)
    x, y = rng.normal(size=(7, 3)), rng.normal(size=(7, 1))
    _, gW, gb = net.loss_and_grads(x, y)
    h = 1e-6
    for k in range(len(net.W)):
        for (i, j) in [(0, 0), (net.W[k].shape[0] - 1, net.W[k].shape[1] - 1)]:
            net.W[k][i, j] += h
            lp = net.loss_and_grads(x, y)[0]
            net.W[k][i, j] -= 2 * h
            lm = net.loss_and_grads(x, y)[0]
            net.W[k][i, j] += h
            assert abs((lp - lm) / (2 * h) - gW[k][i, j]) < 1e-6
        net.b[k][0] += h
        lp = net.loss_and_grads(x, y)[0]
        net.b[k][0] -= 2 * h
        lm = net.loss_and_grads(x, y)[0]
        net.b[k][0] += h
        assert abs((lp - lm) / (2 * h) - gb[k][0]) < 1e-6


def test_mlp_learns_nonlinear_function_on_held_out_data():
    rng = np.random.default_rng(0)
    X = rng.uniform(-2, 2, size=(400, 2)) * [50.0, 0.01] + [1000.0, 5.0]   # ölçekleri farklı girdiler
    def f(X):
        return np.sin((X[:, 0] - 1000) / 25) + 50 * (X[:, 1] - 5)
    y = f(X)
    net = MLP(2, (16, 16), l2=1e-4, seed=0).fit(X[:300], y[:300], epochs=400, lr=0.01)
    err = np.mean((net.predict(X[300:]) - y[300:]) ** 2)
    assert err < 0.05 * np.var(y[300:])          # R² > 0.95


# ---------------------------------------------------------------- akıllı ölçüm

def test_clean_data_few_false_alarms(survey):
    dev = simulated_device(survey.rho, noise=0.005, seed=3)
    r = SmartAcquisition(survey, dev).run()
    karar = [st for st in r.status if st != "warmup"]
    alarm = sum(st in ("repeated", "confirmed", "unstable") for st in karar)
    assert alarm <= 0.10 * len(karar)
    # temiz veride kabul edilen değerler okumalardan sapmaz (gürültü düzeyinde)
    assert np.max(np.abs(np.log(r.rho / survey.rho))) < 0.03


def test_transient_outliers_are_caught_and_replaced(survey):
    dev = simulated_device(survey.rho, noise=0.005, outlier_rate=0.12, seed=7)
    r = SmartAcquisition(survey, dev).run()
    out = [i for i in dev.outliers if r.status[i] != "warmup"]
    assert len(out) >= 5
    yakalanan = [i for i in out if r.repeats[i] > 0]
    assert len(yakalanan) >= 0.9 * len(out)
    # yakalanan ölçümlerde son değer gerçeğe yakın (sıçrama ×2–×5 idi)
    rel = np.abs(np.log(r.rho[yakalanan] / survey.rho[yakalanan]))
    assert np.max(rel) < 0.05


def test_consistent_deviation_is_kept_not_corrected(survey):
    """Tekrarlarda da aynı çıkan sapma gerçek yapıdır: değer modele doğru çekilmez."""
    hedef = [60, 70, 80]
    dev = simulated_device(survey.rho, noise=0.003, persistent={i: 3.0 for i in hedef}, seed=11)
    r = SmartAcquisition(survey, dev).run()
    for i in hedef:
        assert r.status[i] in ("ok", "confirmed")
        assert abs(np.log(r.rho[i] / (3.0 * survey.rho[i]))) < 0.02


def test_physics_prediction_beats_constant_guess(survey):
    """Model güncellemesi sonrası tahmin, sabit (ortanca) tahminden belirgin iyi olmalı."""
    dev = simulated_device(survey.rho, noise=0.003, seed=5)
    r = SmartAcquisition(survey, dev, SmartOptions(use_ml=False)).run()
    late = np.arange(40, survey.n)
    err_pred = np.median(np.abs(np.log10(r.predicted[late] / survey.rho[late])))
    err_const = np.median(np.abs(np.log10(np.median(survey.rho[:40]) / survey.rho[late])))
    assert err_pred < 0.5 * err_const


def test_bad_contact_flags_measurements(survey):
    x_bad = float(survey.mx[50])
    assert bad_contacts({x_bad: 1e5, 0.0: 300.0}, 5000.0) == {round(x_bad, 6)}
    dev = simulated_device(survey.rho, noise=0.005, seed=1)
    r = SmartAcquisition(survey, dev, contact={x_bad: 1e5}).run()
    uses = {i for i in range(survey.n)
            if x_bad in (survey.ax[i], survey.bx[i], survey.mx[i], survey.nx[i])}
    assert {i for i, st in enumerate(r.status) if st == "contact"} == uses
