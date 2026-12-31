"""Veri dosyası gerektirmeyen çekirdek testleri (CI'da çalışır).

    pytest -q
"""
import dataclasses
import os

import numpy as np
import pytest

import yapay_ceres

from elris2d_web import i18n
from elris2d_web.core.datfile import read_dat, write_subset, geometric_factor
from elris2d_web.core.fwd import Forward, make_model
from elris2d_web.core.inversion import Inversion, InvOptions


def write_wenner(path, n_el=25, a_max=6, rho=100.0):
    """Düz yüzeyli Wenner .DAT dosyası (x = dizilim merkezi)."""
    rows = []
    for a in range(1, a_max + 1):
        for i in range(n_el - 3 * a):
            rows.append((i + 1.5 * a, float(a), rho))
    with open(path, "w") as fh:
        fh.write("Sentetik Wenner\n1.0\n1\n%d\n1\n0\n" % len(rows))
        for x, a, r in rows:
            fh.write(f"{x:.2f} {a:.2f} {r:.3f}\n")
        fh.write("0\n0\n0\n0\n")
    return len(rows)


@pytest.fixture(scope="module")
def survey(tmp_path_factory):
    p = tmp_path_factory.mktemp("veri") / "wenner.dat"
    n = write_wenner(p)
    s = read_dat(str(p))
    assert s.n == n
    return s


def test_read_geometry(survey):
    # ilk satır: a=1, merkez 1.5 -> A=0, M=1, N=2, B=3
    assert survey.array == 1
    np.testing.assert_allclose([survey.ax[0], survey.mx[0], survey.nx[0], survey.bx[0]], [0, 1, 2, 3])
    k = geometric_factor(survey)
    np.testing.assert_allclose(k[0], 2 * np.pi * 1.0, rtol=1e-12)


def test_forward_homogeneous_and_jacobian(survey):
    mg = make_model(survey)
    f = Forward(survey, mg)
    f.calibrate()
    # analitik yarı-uzay potansiyeline yakınlık (ağ hatası)
    err = f._V0 * geometric_factor(survey) - 1.0
    assert np.max(np.abs(err)) < 0.05
    # homojen model: rho_a = rho, J satır toplamı = 1
    ra, J = f.run(np.full(mg.nblocks, 50.0), jacobian=True)
    np.testing.assert_allclose(ra, 50.0, rtol=1e-6)
    np.testing.assert_allclose(J.sum(1), 1.0, atol=1e-4)
    # sonlu fark kontrolü
    rng = np.random.default_rng(0)
    rho = 100 * np.exp(rng.normal(0, 0.5, mg.nblocks))
    ra, J = f.run(rho, jacobian=True)
    for b in (0, mg.nblocks // 2, mg.nblocks - 1):
        h = 1e-4
        r2 = rho.copy(); r2[b] *= np.exp(h)
        fd = (np.log(f.run(r2)[0]) - np.log(ra)) / h
        assert np.max(np.abs(fd - J[:, b])) < 1e-3


@pytest.mark.parametrize("opts", [
    InvOptions(max_iter=6),
    InvOptions(max_iter=6, data_norm="L1", model_norm="L1", constraint="model"),
])
def test_inversion_recovers_synthetic(survey, opts):
    inv0 = Inversion(survey, opts)
    blocks = inv0.model.blocks
    xc = 0.5 * (blocks[:, 3] + blocks[:, 4])
    layer = blocks[:, 0].astype(int)
    rho = np.full(inv0.model.nblocks, 100.0)
    rho[(np.abs(xc - 12) < 2.5) & (layer >= 2) & (layer <= 4)] = 10.0   # iletken blok
    ra, _ = inv0.fwd.run(rho)
    syn = dataclasses.replace(survey, rho=ra)
    hist = Inversion(syn, opts).run()
    assert hist[0].rms > 5.0
    assert hist[-1].rms < 0.3 * hist[0].rms
    assert hist[-1].rms < 3.0


@pytest.mark.parametrize("kind", ["voronoi", "triangle"])
def test_poly_cells(survey, kind):
    """Voronoi / üçgen hücreler: kutuyu tam kaplar, her hücre FEM elemanı alır,
    Jacobian sonlu farkla tutarlı ve sentetik iletken bulunur."""
    from elris2d_web import server
    opts = InvOptions(max_iter=6, cell_kind=kind)
    inv0 = Inversion(survey, opts)
    mg, c = inv0.model, inv0.model.cells
    assert mg.kind == kind and mg.nblocks == c.n > 20
    x0, x1, zb = c.box
    area = sum(0.5 * abs(np.dot(p[:, 0], np.roll(p[:, 1], -1)) - np.dot(p[:, 1], np.roll(p[:, 0], -1))) for p in c.polys)
    assert abs(area - (x1 - x0) * zb) < 1e-6 * (x1 - x0) * zb          # boşluksuz, örtüşmesiz
    assert np.all(np.bincount(inv0.fwd.mesh.cell_block, minlength=c.n) > 0)
    # homojen model ve sonlu fark
    rho = 100 * np.exp(np.random.default_rng(1).normal(0, 0.4, c.n))
    ra, J = inv0.fwd.run(rho, jacobian=True)
    b = c.n // 3
    r2 = rho.copy(); r2[b] *= np.exp(1e-4)
    fd = (np.log(inv0.fwd.run(r2)[0]) - np.log(ra)) / 1e-4
    assert np.max(np.abs(fd - J[:, b])) < 1e-3
    # sentetik iletken
    cx, cz = c.centroids.T
    rho = np.full(c.n, 100.0)
    rho[(np.abs(cx - 12) < 2.5) & (cz > 1.0) & (cz < 3.0)] = 10.0
    syn = dataclasses.replace(survey, rho=inv0.fwd.run(rho)[0])
    hist = Inversion(syn, opts).run()
    assert hist[-1].rms < 0.3 * hist[0].rms
    # sunucu yükü: çokgenler + pürüzsüz ızgara
    inv0.m = np.log(rho)
    p = server._model_payload(inv0)
    assert p["kind"] == kind and len(p["polys"]) == c.n
    g = server._smooth_any(p, rho)
    assert len(g["log10"]) == g["nx"] * g["nz"] and np.all(np.isfinite(g["log10"]))


def test_server_endpoints(survey, tmp_path):
    from elris2d_web import server
    write_wenner(tmp_path / "a.dat")
    c = server.app.test_client()
    r = c.get("/api/browse?path=" + str(tmp_path)).get_json()
    assert [f["name"] for f in r["files"]] == ["a.dat"]
    d = c.post("/api/load", json={"path": str(tmp_path / "a.dat")}).get_json()
    assert d["n"] == survey.n
    assert d["saved"] is None
    assert c.get("/").status_code == 200


GENEL = (b"Genel \xfe IP\r\n1.0\r\n11\r\n0\r\nType of measurement (0=app. resistivity,1=resistance)\r\n0\r\n"
         b"  4  \r\n0\r\n1\r\nChargeability\r\nmsec\r\n0.1,1.0\r\n"
         b"4,0.0,0,3.0,0,1.0,0,2.0,0,100.10,5.0\r\n4,1.0,0,4.0,0,2.0,0,3.0,0,101.50,6.0\r\n\r\n"
         b"4,2.0,0,5.0,0,3.0,0,4.0,0,102.00,7.0\r\n3,0.0,0,2.0,0,3.0,0,103.00,8.0\r\n"
         b"Topography in separate list\r\n2\r\n2\r\n0.0,10.5\r\n5.0,11.5\r\n1\r\n0\r\n0\r\n")


def test_save_copy(tmp_path):
    """Ayıklanmış kopya: yalnız çıkarılan satırlar ve veri sayısı değişir, özgün dosyaya dokunulmaz."""
    from elris2d_web import server
    src, dst = tmp_path / "g.dat", tmp_path / "k.dat"
    src.write_bytes(GENEL)
    assert write_subset(str(src), str(dst), [1, 3]) == 2
    beklenen = GENEL.replace(b"  4  \r\n", b"  2  \r\n")
    for i in (1, 3):
        beklenen = beklenen.replace([ln for ln in GENEL.split(b"\r\n") if ln.endswith((b",6.0", b",8.0"))][i // 2] + b"\r\n", b"")
    assert dst.read_bytes() == beklenen and src.read_bytes() == GENEL
    a, b = read_dat(str(src)), read_dat(str(dst))
    np.testing.assert_array_equal(b.rho, a.rho[[0, 2]])
    np.testing.assert_array_equal(b.ip, a.ip[[0, 2]])
    np.testing.assert_array_equal(b.topo, a.topo)
    c = server.app.test_client()
    post = lambda **k: c.post("/api/savecopy", json={"src": str(src), "n": 4, "mask": [0], **k})
    r = post(path=str(tmp_path / "yeni")).get_json()
    assert r["path"].endswith("yeni.dat") and r["n"] == 3 and read_dat(r["path"]).n == 3
    assert post(path=str(tmp_path / "yeni")).status_code == 409              # sessizce üzerine yazmaz
    assert post(path=str(src)).status_code == 400                            # özgün dosya korunur
    assert post(path=str(dst), mask=[0, 1, 2, 3]).status_code == 400
    assert post(path=str(dst), mask=[9]).status_code == 400
    assert post(path=str(dst), n=5).status_code == 409                       # dosya sonradan değişmiş
    assert src.read_bytes() == GENEL and sorted(os.listdir(tmp_path)) == ["g.dat", "k.dat", "yeni.dat"]


def test_result_save_and_reload(tmp_path):
    """Biten ters çözüm <ad>.elris2d.json olarak kaydedilir ve dosya açılınca geri yüklenir."""
    import time
    from elris2d_web import server
    p = tmp_path / "b.dat"
    write_wenner(p, n_el=16, a_max=4)
    c = server.app.test_client()
    jid = c.post("/api/invert", json={"path": str(p), "options": {"max_iter": 2}, "mask": [0]}).get_json()["job"]
    for _ in range(600):
        r = c.get(f"/api/job/{jid}").get_json()
        if r["status"] in ("bitti", "iptal", "hata"):
            break
        time.sleep(0.05)
    assert r["status"] == "bitti", r.get("error")
    assert r["file"] and os.path.isfile(r["file"])
    files = c.get("/api/browse?path=" + str(tmp_path)).get_json()["files"]
    assert files[0]["has_result"] is True
    d = c.post("/api/load", json={"path": str(p)}).get_json()
    sv = d["saved"]
    assert sv and sv["mask"] == [0] and not sv["stale"]
    j = c.get(f"/api/job/{sv['job']}?since=0").get_json()
    assert len(j["history"]) == len(r["history"]) > 1
    assert j["model"]["nblocks"] == len(j["history"][-1]["rho"])
    assert c.get(f"/api/job/{sv['job']}/export?fmt=data").status_code == 200
    assert c.get(f"/api/job/{sv['job']}/export?fmt=xyz").status_code == 200


def test_volume_save_and_open(tmp_path):
    """Hacim .elris3d olarak kaydedilir; bellekte olmasa da aynen açılır, bozuk dosya reddedilir."""
    from elris2d_web import server
    from elris2d_web.core.geo import Volume
    x, y, z = 412340.5 + np.arange(5) * 0.5, 4041880.2 + np.arange(4) * 0.5, np.array([0.5, 1.0, 1.5])
    v = np.random.default_rng(0).normal(2, 0.3, (3, 4, 5))
    v[:, 0, 0] = np.nan
    V = Volume(x, y, z, v, [("Hat ğ1", np.array([[x[0], y[0]], [x[-1], y[0]]]))], 0.75)
    a = server._register_volume(V, ["Hat ğ1"], [2.5])
    c = server.app.test_client()
    view = {"opts": {"cCmap": "jet"}, "k": 2}
    r = c.post("/api/geo/savevol", json={"id": a["id"], "path": str(tmp_path / "h"), "view": view}).get_json()
    assert r["path"].endswith("h.elris3d") and os.listdir(tmp_path) == ["h.elris3d"]
    # uzantısız ad var olan dosyanın üzerine sessizce yazmaz
    assert c.post("/api/geo/savevol", json={"id": a["id"], "path": str(tmp_path / "h")}).status_code == 409
    server.VOLS.clear()
    b = c.post("/api/geo/openvol", json={"path": r["path"]}).get_json()
    for k in ("data", "origin", "step", "nx", "ny", "nz", "depths", "traces", "lines", "rms", "halfwidth", "cover"):
        assert a[k] == b[k], k
    assert b["view"] == view and b["id"] != a["id"]
    assert c.post("/api/geo/iso", json={"id": b["id"], "levels": [100]}).get_json()["surfaces"][0]["n"] > 0
    assert c.get(f"/api/geo/export/{b['id']}").status_code == 200
    bad = tmp_path / "bozuk.elris3d"
    bad.write_bytes(b"bu bir hacim degil")
    e = c.post("/api/geo/openvol", json={"path": str(bad)})
    assert e.status_code == 400 and "geçerli" in e.get_json()["error"]


def test_volume_coverage():
    """Kesitin alt köşeleri kapsam dışı (eksi), ortası ve yüzeyi kapsam içi; hacme ve dosyaya taşınır."""
    from elris2d_web.core.geo import LineGrid, build_volume, coverage_margin
    gx, gz = np.linspace(0, 20, 41), np.linspace(0, 4, 9)
    x = np.array([1.5, 18.5, 6.0, 14.0, 10.0]); d = np.array([0.5, 0.5, 2.0, 2.0, 4.0])
    M = coverage_margin(gx, gz, x, d, 0.0, 20.0, 4.0)
    assert M[-1, 0] < 0 and M[-1, -1] < 0 and M[-1, 20] > 0 and np.all(M[0] >= 0)
    lines = [LineGrid(f"L{i}", np.column_stack([gx, np.full(41, 2.0 * i)]), gz, np.full((9, 41), 2.0),
                      np.array([[0, 2.0 * i], [20, 2.0 * i]]), 1.0, M) for i in range(3)]
    V = build_volume(lines, n_levels=8)
    assert V.margin.shape == V.log10.shape and np.array_equal(np.isfinite(V.margin), np.isfinite(V.log10))
    j, i0, ic = len(V.y) // 2, np.argmin(abs(V.x - 0.6)), np.argmin(abs(V.x - 10))
    assert V.margin[-1, j, i0] < 0 < V.margin[-1, j, ic]
    lines[0].margin = None                      # bilgi eksikse kapsam yok, hacim yine kurulur
    assert build_volume(lines, n_levels=8).margin is None


def test_band_surface():
    """Eşik hacmi: bütün hacim kutu gibi kapanır; sınırlar arasında kalan bölge doğru yerde kesilir."""
    from elris2d_web.core.geo import band_surface, isosurface
    x, y, z = np.arange(6) * 0.5, np.arange(5) * 0.5, np.arange(4) * 1.0 + 1
    vol = np.broadcast_to(z[:, None, None], (4, 5, 6)).copy()
    area = lambda T: 0.5 * np.linalg.norm(np.cross(T[:, 1, :3] - T[:, 0, :3], T[:, 2, :3] - T[:, 0, :3]), axis=1).sum()
    T = band_surface(vol, x, y, z, attrs=(vol * 2,))
    assert T.shape[2] == 5 and np.isclose(area(T), 2 * (2.5 * 2 + 2.5 * 3 + 2 * 3))
    assert np.allclose(T[..., 3], T[..., 2]) and np.allclose(T[..., 4], 2 * T[..., 2])
    B = band_surface(vol, x, y, z, 1.4, 3.25)
    assert np.isclose(B[..., 2].min(), 1.4) and np.isclose(B[..., 2].max(), 3.25)
    assert np.isclose(area(B), 2 * (2.5 * 2 + 2.5 * 1.85 + 2 * 1.85))
    assert len(band_surface(vol, x, y, z, 8, 9)) == 0
    vol[:, :, 0] = np.nan                       # boş kenar: yüzey ilk dolu düğümde
    assert np.isclose(band_surface(vol, x, y, z)[..., 0].min(), 0.5)
    assert np.isclose(area(isosurface(vol, x, y, z, 2.5)), 2.0 * 2.0)


def test_quit_and_port_choice(monkeypatch):
    """Kapat düğmesi: süren iş varken sorar; JSON dışı istek kapatamaz. Dolu portta ikinci sunucu açılmaz."""
    import threading
    from werkzeug.serving import make_server
    from elris2d_web import server
    done = threading.Event()
    monkeypatch.setattr(server, "_exit", done.set)
    monkeypatch.setattr(server, "JOBS", {"a": {"status": "çalışıyor"}, "b": {"status": "bitti"}})
    c = server.app.test_client()
    assert c.post("/api/quit", data="{}", content_type="text/plain").status_code == 415
    r = c.post("/api/quit", json={})
    assert r.status_code == 409 and r.get_json()["busy"] == 1
    assert not done.wait(0.6)
    assert c.post("/api/quit", json={"force": True}).status_code == 200 and done.wait(5)
    s = make_server("127.0.0.1", 0, server.app, threaded=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        assert server._pick_port(s.port) == (s.port, True)
        monkeypatch.setattr(server, "_same_app", lambda p: False)      # başka program
        with pytest.raises(SystemExit):
            server._pick_port(s.port)
        monkeypatch.setenv("PORT", str(s.port))
        p, running = server._pick_port(None)
        assert p != s.port and not running
    finally:
        s.shutdown()


# ---------------------------------------------------------------- veri hazırlama, CERES raporu, ağırlık
def test_ceres_report_and_check(tmp_path):
    """Raporun okunması (boş STD hücreleri dahil), bozuk ölçülerin ve elektrotların bulunması."""
    from elris2d_web.core import ceres, qc
    p = str(tmp_path / "bozuk.dat")
    truth, _ = yapay_ceres.make(p, **yapay_ceres.SAMPLES["06_YAPAY_bozuk_veri.dat"])
    s = read_dat(p)
    r = ceres.load(p, s)
    assert r.matched == s.n and np.all(np.isfinite(r.err)) and np.all(np.isnan(r.values["std"]))
    c = qc.check(s, r)
    found = set(c["suspect"])
    for k in ("poor", "spike", "neg"):
        assert set(truth[k]) <= found, k
    everything = set(np.concatenate(list(truth.values())))
    assert len(everything - found) <= 1 and len(found - everything) <= 5
    assert [(b["e"], b["role"]) for b in c["electrodes"]["bad"]] == [(23, "p")]
    # çıkarılanlar yeniden önerilmez; kapalı denetim öneri üretmez
    assert not found & set(qc.check(s, r, removed=list(found))["suspect"])
    assert not len(qc.check(s, None, (), dict.fromkeys(qc.DEFAULTS))["suspect"])

    p = str(tmp_path / "temas.dat")
    truth, _ = yapay_ceres.make(p, **yapay_ceres.SAMPLES["07_YAPAY_temas_direnci.dat"])
    s = read_dat(p)
    r = ceres.load(p, s)
    assert r.matched == s.n and 0 < np.isnan(r.values["std"]).sum() < s.n and np.all(np.isfinite(r.err))
    c = qc.check(s, r)
    assert set(c["flags"]["rc"]) == set(truth["rc"])
    assert {(b["e"], b["role"]) for b in c["electrodes"]["bad"]} == {(8, "c"), (19, "c")}


def test_ceres_wrong_report(tmp_path):
    """Başka bir ölçümün raporu ya da sıradan bir .txt kullanılmaz."""
    from elris2d_web.core import ceres
    a, b = tmp_path / "a.dat", tmp_path / "b.dat"
    yapay_ceres.make(str(a), seed=1)
    yapay_ceres.make(str(b), spikes=5, seed=2)
    (tmp_path / "a.txt").write_bytes((tmp_path / "b.txt").read_bytes())
    s = read_dat(str(a))
    s.rho = s.rho * 1.5
    assert ceres.load(str(a), s) is None
    (tmp_path / "a.txt").write_text("CERES notları", encoding="utf-8")
    assert ceres.load(str(a), read_dat(str(a))) is None
    (tmp_path / "a.txt").unlink()
    assert ceres.load(str(a), read_dat(str(a))) is None


def test_ceres_copy_keeps_report(tmp_path):
    """Ayıklanmış kopyanın yanına raporun kopyası da yazılır; başka bir .txt'nin üzerine yazılmaz."""
    from elris2d_web import server
    from elris2d_web.core import ceres
    src, dst = str(tmp_path / "a.dat"), str(tmp_path / "k.dat")
    yapay_ceres.make(src, repeats=3, seed=3)
    n = read_dat(src).n
    before = (tmp_path / "a.txt").read_bytes()
    c = server.app.test_client()
    post = lambda mask: c.post("/api/savecopy", json={"src": src, "n": n, "mask": mask, "path": dst}).get_json()
    full = ceres.load(src, read_dat(src))
    for mask in ([0, 5, 7], [2]):                 # ikincisi kendi kopyasını yeniler
        assert post(mask)["report"].endswith("k.txt")
        r = ceres.load(dst, read_dat(dst))
        assert r.matched == n - len(mask) == len(r.lines)
        np.testing.assert_array_equal(r.err, np.delete(full.err, mask))
    (tmp_path / "k.txt").write_text("saha notları", encoding="utf-8")
    assert post([1])["report"] is None and (tmp_path / "k.txt").read_text(encoding="utf-8") == "saha notları"
    assert (tmp_path / "a.txt").read_bytes() == before


def test_weighting(tmp_path):
    """Ölçü hatasına göre ağırlık, gürültülü elektrotların modeli bozmasını azaltır; varsayılan çözüm değişmez."""
    from elris2d_web.core import ceres
    from elris2d_web.core.inversion import data_weights
    w = data_weights([0.1, 0.2, np.nan, 50.0], 2.0)
    np.testing.assert_allclose(w.mean(), 1.0)
    assert w[3] < 0.01 * w[0] and abs(w[0] / w[1] - 1) < 0.02 and w[2] > w[3]
    p, temiz = str(tmp_path / "g.dat"), str(tmp_path / "t.dat")
    yapay_ceres.make(p, bad_pot=(12, 24), seed=1)
    yapay_ceres.make(temiz, seed=1)
    ref = np.log(Inversion(read_dat(temiz)).run()[-1].rho)
    fark = {}
    for name, kw in (("eşit", {}), ("ceres", {"weighting": "ceres"})):
        s = read_dat(p)
        s.err = ceres.load(p, s).err
        s.rho = np.abs(s.rho)
        h = Inversion(s, InvOptions(**kw)).run()
        fark[name] = np.sqrt(np.mean((np.log(h[-1].rho) - ref) ** 2))
        assert (h[-1].wrms is None) == (name == "eşit")
    assert fark["ceres"] < 0.5 * fark["eşit"], fark


def test_data_check_endpoint(tmp_path):
    """Pencerenin kullandığı uç nokta; negatif veriyle ters çözüm açık bir hata verir."""
    import time
    from elris2d_web import server
    p = str(tmp_path / "a.dat")
    yapay_ceres.make(p, negative=2, seed=4)
    c = server.app.test_client()
    d = c.post("/api/load", json={"path": p}).get_json()
    assert d["ceres"]["matched"] == d["n"]
    q = c.post("/api/qc", json={"path": p, "n": d["n"], "mask": [], "limits": {"dev": None}}).get_json()
    assert len(q["flags"]["neg"]) == 2 and q["flags"]["dev"] == [] and sum(len(v["idx"]) for v in q["levels"]) == d["n"]
    assert c.post("/api/qc", json={"path": p, "n": 1}).status_code == 409
    for mask, status in (([], "hata"), (q["suspect"], "bitti")):
        jid = c.post("/api/invert", json={"path": p, "options": {"max_iter": 1, "weighting": "ceres"}, "mask": mask}).get_json()["job"]
        for _ in range(600):
            r = c.get(f"/api/job/{jid}").get_json()
            if r["status"] in ("bitti", "hata"):
                break
            time.sleep(0.05)
        assert r["status"] == status, r
    assert r["weights"]["floor"] == 2.0 and r["history"][-1]["wrms"] > 0


@pytest.fixture(autouse=True)
def _turkish():
    i18n.set_lang("tr")
    yield
    i18n.set_lang("tr")


def _page_strings():
    """Arayüzde çevrilen metinler: T("…") / T`…` anahtarları ve HTML yazıları."""
    import html
    import json
    import re
    web = os.path.join(os.path.dirname(i18n.__file__), "web")
    read = lambda f: open(os.path.join(web, f), encoding="utf-8").read()
    src = read("i18n.js")
    d = dict(json.loads("[" + m + "]") for m in re.findall(r'^  (".*?(?<!\\)": ".*"),$', src, re.M)
             for m in [m.replace('": "', '", "', 1)])
    keys = [json.loads(q) for f in ("app.js", "map.js", "prep.js") for q in re.findall(r'\bT\(("(?:[^"\\]|\\.)*")\)', read(f))]
    for f in ("index.html", "map.html"):
        t = re.sub(r"<!--.*?-->|<script.*?</script>", "", read(f), flags=re.S)
        keys += [" ".join(html.unescape(x).split()) for x in re.findall(r">([^<>]+)<", t)]
        keys += [html.unescape(x) for x in re.findall(r'(?:title|placeholder)="([^"]+)"', t)]
    return d, keys


def test_translations_complete():
    """Türkçe harf içeren her metnin İngilizcesi var ve yer tutucular aynı."""
    import re
    d, keys = _page_strings()
    for k, v in d.items():
        assert (k[:len(k) - len(k.lstrip())], k[len(k.rstrip()):]) == (v[:len(v) - len(v.lstrip())], v[len(v.rstrip()):]), k
    d = {" ".join(k.split()): v for k, v in d.items()}
    tr_chars = set("çğışÇĞİŞ")
    missing = sorted({k for k in keys if set(k) & tr_chars and " ".join(k.split()) not in d and k != "İrfan Akca"})
    assert len(d) > 400 and not missing, missing
    for k, v in list(d.items()) + list(i18n.EN.items()):
        assert sorted(re.findall(r"\{[^}]*\}", k)) == sorted(re.findall(r"\{[^}]*\}", v)), k
        assert not set(v) & tr_chars, v


def test_server_language(tmp_path):
    from elris2d_web.server import app
    c = app.test_client()
    n = write_wenner(tmp_path / "a.dat")
    p = str(tmp_path / "yok")
    en, tr_ = {"X-Lang": "en"}, {"X-Lang": "tr"}
    assert c.get("/api/browse", query_string={"path": p}, headers=en).get_json()["error"].startswith("Folder not found")
    assert c.get("/api/browse", query_string={"path": p}, headers=tr_).get_json()["error"].startswith("Klasör bulunamadı")
    assert n > 0 and i18n.lang == "tr"

