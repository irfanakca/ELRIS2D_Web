"""ELRIS2D_Web – yerel web sunucusu.

Çalıştırma:  elris2d-web             (kurulumdan sonra)
             python -m elris2d_web   ->  tarayıcıda http://127.0.0.1:8765
"""
from __future__ import annotations

import io
import os
import string
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from dataclasses import asdict, fields

import numpy as np
from flask import Flask, jsonify, request, send_from_directory, Response
from scipy.interpolate import griddata

from . import __version__
from .core.datfile import read_dat, median_depth, ARRAY_NAMES
from .core.inversion import Inversion, InvOptions

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
# Başlangıç klasörü: --dir / ELRIS2D_DIR, yoksa programın başlatıldığı klasör
DEFAULT_DIR = os.environ.get("ELRIS2D_DIR") or os.getcwd()
DATA_EXT = (".dat",)

app = Flask(__name__, static_folder=None)
JOBS: dict[str, dict] = {}
_header_cache: dict[tuple, dict] = {}


# ---------------------------------------------------------------- yardımcılar
def _quick_header(path: str) -> dict:
    """Dosya listesi için hızlı başlık okuma (önbellekli)."""
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = (path, st.st_mtime, st.st_size)
    if key in _header_cache:
        return _header_cache[key]
    info = {}
    try:
        with open(path, "r", encoding="latin-1", errors="replace") as fh:
            lines = [fh.readline() for _ in range(8)]
        lines = [l.strip() for l in lines if l.strip()]
        arr = int(float(lines[2].replace(",", " ").split()[0]))
        info["array"] = ARRAY_NAMES.get(arr, f"Tip {arr}")
        if arr == 11:
            info["n"] = int(float(lines[6].split()[0])) if len(lines) > 6 else None
        else:
            info["n"] = int(float(lines[3].split()[0]))
        info["title"] = lines[0].strip('"')[:60]
    except Exception:
        info["array"] = "?"
    _header_cache[key] = info
    return info


def _survey_payload(s, mask=None):
    doi = median_depth(s)
    mid = s.midpoints()
    el = s.electrodes()
    a_sp = np.nanmax(np.column_stack([s.ax, s.bx, s.mx, s.nx]), 1) - np.nanmin(np.column_stack([s.ax, s.bx, s.mx, s.nx]), 1)
    return {
        "title": s.title, "unit": s.unit, "array": s.array_name, "n": s.n,
        "x": mid.tolist(), "depth": doi.tolist(), "rho": s.rho.tolist(),
        "spread": a_sp.tolist(),
        "ip": None if s.ip is None else s.ip.tolist(), "ip_unit": s.ip_unit,
        "electrodes": el[:, 0].tolist(),
        "topo": None if s.topo is None else s.topo.tolist(),
        "warnings": s.warnings,
        "abmn": [[None if not np.isfinite(v) else float(v) for v in row]
                 for row in np.column_stack([s.ax, s.bx, s.mx, s.nx])],
    }


def _grid_pseudo(x, z, v, nx=320, nz=120, log=True):
    """Yapma kesit ızgarası: log-uzayda doğrusal enterpolasyon; ızgara her yerde
    doludur (dışı en yakın değerle) ve görünür alan, istemcide veri noktalarının
    dışbükey örtüsüyle (pürüzsüz çokgen) kırpılır -> kenarlarda basamak/bozukluk yok."""
    from scipy.spatial import ConvexHull
    x, z, v = (np.asarray(a, float) for a in (x, z, v))
    ok = np.isfinite(v) & ((v > 0) if log else True)
    x, z, v = x[ok], z[ok], v[ok]
    if len(x) < 3 or np.ptp(x) == 0 or np.ptp(z) == 0:
        return None
    gx = np.linspace(x.min(), x.max(), nx)
    gz = np.linspace(z.min(), z.max(), nz)
    X, Z = np.meshgrid(gx, gz)
    sc = np.ptp(x) / max(np.ptp(z), 1e-9)   # derinliği x ile kıyaslanabilir yap
    pts = np.column_stack([x, z * sc])
    vals = np.log10(v) if log else v
    try:
        G = griddata(pts, vals, (X, Z * sc), method="linear")
        Gn = griddata(pts, vals, (X, Z * sc), method="nearest")
        G = np.where(np.isfinite(G), G, Gn)
        hull = ConvexHull(pts)
        poly = [[float(x[i]), float(z[i])] for i in hull.vertices]
    except Exception:
        return None
    return {"x0": float(gx[0]), "x1": float(gx[-1]), "z0": float(gz[0]), "z1": float(gz[-1]),
            "nx": nx, "nz": nz, "clip": poly,
            "log10": [round(float(t), 5) for t in G.ravel()]}


def _smooth_blocks(m: dict, vals, xr=None, nx=360, nz=140, log=True):
    """Katmanlı blok modelinden pürüzsüz ızgara (ayrılabilir doğrusal enterpolasyon).

    1) her katmanda blok merkezleri arasında x boyunca enterpolasyon,
       kenarlarda sabit uzatma (model ilk-son elektroda kadar tam genişlik);
    2) katman merkezleri arasında derinlik boyunca enterpolasyon.
    Dışbükey örtü / en yakın komşu kaynaklı kenar bozuklukları oluşmaz.
    """
    x0, x1 = np.asarray(m["x0"], float), np.asarray(m["x1"], float)
    z0, z1 = np.asarray(m["z0"], float), np.asarray(m["z1"], float)
    v = np.asarray(vals, float)
    v = np.log10(np.maximum(v, 1e-12)) if log else v
    if xr is None:
        xr = (float(x0.min()), float(x1.max()))
    zb = float(z1.max())
    gx = np.linspace(xr[0], xr[1], nx)
    gz = np.linspace(0.0, zb, nz)
    layers = sorted(set(zip(z0.round(9), z1.round(9))))
    zc, rows = [], []
    for a, b in layers:
        s = (np.abs(z0 - a) < 1e-6) & (np.abs(z1 - b) < 1e-6)
        cx = 0.5 * (x0[s] + x1[s])
        o = np.argsort(cx)
        rows.append(np.interp(gx, cx[o], v[s][o]))
        zc.append(0.5 * (a + b))
    rows = np.array(rows)
    zc = np.array(zc)
    G = np.empty((nz, nx))
    for i in range(nx):
        G[:, i] = np.interp(gz, zc, rows[:, i])
    return {"x0": float(gx[0]), "x1": float(gx[-1]), "z0": 0.0, "z1": zb, "nx": nx, "nz": nz,
            "log10": [round(float(t), 5) for t in G.ravel()]}


def _model_payload(inv: Inversion):
    mg = inv.model
    b = mg.blocks
    lay = b[:, 0].astype(int)
    tops = np.concatenate([[0.0], mg.layer_depths[:-1]])
    out = {"x0": b[:, 3].tolist(), "x1": b[:, 4].tolist(),
           "z0": tops[lay].tolist(), "z1": mg.layer_depths[lay].tolist(),
           "layer": lay.tolist(), "nblocks": int(mg.nblocks),
           "layer_depths": mg.layer_depths.tolist(), "col_edges": mg.col_edges.tolist(),
           "kind": mg.kind}
    if mg.cells is not None:   # Voronoi / üçgen: çokgen köşeleri ve ağırlık merkezleri
        c = mg.cells
        out["polys"] = [np.round(p, 4).ravel().tolist() for p in c.polys]
        out["cx"] = np.round(c.centroids[:, 0], 4).tolist()
        out["cz"] = np.round(c.centroids[:, 1], 4).tolist()
        out["z0"] = [float(p[:, 1].min()) for p in c.polys]
        out["z1"] = [float(p[:, 1].max()) for p in c.polys]
        out["box"] = list(c.box)
    return out


def _smooth_poly(m: dict, vals, xr=None, nx=360, nz=140, log=True, support=2.0):
    """Çokgen hücreli modelden pürüzsüz ızgara: kompakt destekli çekirdeklerle
    ağırlıklı ortalama (Shepard / Nadaraya–Watson, Wendland C2 çekirdeği).

    Her hücrenin çekirdek yarıçapı kendi boyutuyla orantılıdır:
    R_i = support × √alan_i  (yüzeydeki küçük hücrelerde dar, derindeki büyük
    hücrelerde geniş).  Çekirdek R dışında tam sıfır ve her hücrede sabit
    olduğundan alan her yerde süreklidir: doğrusal Delaunay enterpolasyonundaki
    ince uzun üçgenler ve en-yakın-k kesmesinden doğan sıçramalar (konturlarda
    "noktacıklar", tırtıklar) oluşmaz.  Gerçek (eşit ölçekli) x–z kullanılır."""
    from scipy.spatial import cKDTree
    cx, cz = np.asarray(m["cx"], float), np.asarray(m["cz"], float)
    v = np.asarray(vals, float)
    v = np.log10(np.maximum(v, 1e-12)) if log else v
    x0, x1, zb = m["box"]
    if xr is None:
        xr = (x0, x1)
    # hücre boyutu = √alan (çokgen köşelerinden)
    area = np.empty(len(cx))
    for i, p in enumerate(m["polys"]):
        P = np.asarray(p, float).reshape(-1, 2)
        area[i] = 0.5 * abs(np.dot(P[:, 0], np.roll(P[:, 1], -1)) - np.dot(P[:, 1], np.roll(P[:, 0], -1)))
    R = support * np.sqrt(np.maximum(area, 1e-12))
    gx = np.linspace(xr[0], xr[1], nx)
    gz = np.linspace(0.0, zb, nz)
    X, Z = np.meshgrid(gx, gz)
    q = np.column_stack([X.ravel(), Z.ravel()])
    k = min(64, len(cx))
    d, idx = cKDTree(np.column_stack([cx, cz])).query(q, k=k)
    d, idx = d.reshape(len(q), k), idx.reshape(len(q), k)
    t = np.clip(d / R[idx], 0.0, 1.0)
    w = (1 - t) ** 4 * (4 * t + 1)                     # Wendland C2, R dışında 0
    ws = w.sum(1)
    G = np.where(ws > 0, (w * v[idx]).sum(1) / np.where(ws > 0, ws, 1), v[idx[:, 0]])
    return {"x0": float(gx[0]), "x1": float(gx[-1]), "z0": 0.0, "z1": zb, "nx": nx, "nz": nz,
            "log10": [round(float(t), 5) for t in G]}


def _smooth_any(m: dict, vals, xr=None, log=True):
    if m.get("kind") in ("voronoi", "triangle") and "cx" in m:
        return _smooth_poly(m, vals, xr=xr, log=log)
    return _smooth_blocks(m, vals, xr=xr, log=log)


def _smooth_model(inv: Inversion, rho, log=True):
    el = inv.s.electrodes()[:, 0]
    return _smooth_any(_model_payload(inv), rho, xr=(float(el.min()), float(el.max())), log=log)


# ---------------------------------------------------------------- sonuç kaydı
RESULT_EXT = ".elris2d.json"
RESULT_VERSION = 1


def _result_paths(data_path: str) -> list[str]:
    """Sonuç dosyasının aday yerleri: veri dosyasının yanı, yoksa kullanıcı klasörü."""
    import hashlib
    side = os.path.splitext(data_path)[0] + RESULT_EXT
    h = hashlib.sha1(os.path.normcase(os.path.abspath(data_path)).encode("utf-8")).hexdigest()[:16]
    home = os.path.join(os.path.expanduser("~"), ".elris2d", "results",
                        f"{os.path.splitext(os.path.basename(data_path))[0]}_{h}{RESULT_EXT}")
    return [side, home]


def _find_result(data_path: str) -> str | None:
    for p in _result_paths(data_path):
        if os.path.isfile(p):
            return p
    return None


def _g(v):  # 6 anlamlı basamak: dosya küçük kalır
    return None if v is None or not np.isfinite(v) else float(f"{v:.6g}")


def _save_result(job: dict) -> str | None:
    """Biten ters çözümü JSON olarak kaydeder; kaydedilen yolu döndürür."""
    import json
    path = job["path"]
    try:
        st = os.stat(path)
    except OSError:
        return None
    rec = {
        "format": "ELRIS2D_Web result", "version": RESULT_VERSION, "app_version": __version__,
        "saved": time.strftime("%Y-%m-%d %H:%M:%S"),
        "data": {"name": os.path.basename(path), "size": st.st_size, "mtime": st.st_mtime},
        "options": job.get("opts", {}), "mask": job.get("mask", []), "status": job["status"],
        "mesh": job.get("mesh"), "model": job["model"], "keep": job["keep"],
        "history": [{"it": h["it"], "rms": _g(h["rms"]), "lam": _g(h.get("lam")), "time": _g(h.get("time")),
                     "step": _g(h.get("step")), "rho": [_g(v) for v in h["rho"]],
                     "calc": [_g(v) for v in h["calc"]]} for h in job["history"]],
        "sens": [_g(v) for v in job["sens"]] if job.get("sens") is not None else None,
        "ip": None if not job.get("ip") else {"m": [_g(v) for v in job["ip"]["m"]],
                                              "calc": [_g(v) for v in job["ip"]["calc"]],
                                              "rms": _g(job["ip"]["rms"])},
    }
    txt = json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
    for p in _result_paths(path):
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(txt)
            os.replace(tmp, p)
            # eski konumda kalmış kayıt varsa (ör. önceden yazılamayan klasör) güncel olanı tek bırak
            for q in _result_paths(path):
                if q != p and os.path.isfile(q):
                    try:
                        os.remove(q)
                    except OSError:
                        pass
            return p
        except OSError:
            continue
    return None


def _load_result(data_path: str) -> dict | None:
    """Kayıtlı sonucu okuyup bir iş (JOBS) olarak kaydeder; istemci için özet döndürür."""
    import json
    p = _find_result(data_path)
    if not p:
        return None
    try:
        with open(p, encoding="utf-8") as fh:
            rec = json.load(fh)
        if rec.get("format") != "ELRIS2D_Web result" or not rec.get("history"):
            return None
        st = os.stat(data_path)
        d = rec.get("data", {})
        stale = d.get("size") != st.st_size or abs(d.get("mtime", 0) - st.st_mtime) > 2
        jid = "kayit-" + uuid.uuid4().hex[:8]
        JOBS[jid] = {"status": rec.get("status", "bitti"), "history": rec["history"], "path": data_path,
                     "opts": rec.get("options", {}), "mask": rec.get("mask", []), "model": rec["model"],
                     "keep": rec["keep"], "sens": rec.get("sens"), "ip": rec.get("ip"),
                     "mesh": rec.get("mesh"), "created": time.time(), "file": p}
        return {"job": jid, "file": p, "saved": rec.get("saved"), "stale": stale,
                "options": rec.get("options", {}), "mask": rec.get("mask", []),
                "status": rec.get("status", "bitti")}
    except Exception:
        return None


def _apply_mask(s, mask):
    if not mask:
        return s
    keep = np.ones(s.n, bool)
    keep[np.array(mask, int)] = False
    for f_ in ("ax", "bx", "mx", "nx", "az", "bz", "mz", "nz", "rho"):
        setattr(s, f_, getattr(s, f_)[keep])
    if s.ip is not None:
        s.ip = s.ip[keep]
    return s, keep


# ---------------------------------------------------------------- statik
@app.route("/")
def index():
    return send_from_directory(WEB, "index.html")


@app.route("/<path:p>")
def static_files(p):
    return send_from_directory(WEB, p)


# ---------------------------------------------------------------- dosya gezgini
@app.get("/api/drives")
def drives():
    out = []
    if os.name == "nt":
        for d in string.ascii_uppercase:
            if os.path.exists(f"{d}:\\"):
                out.append(f"{d}:\\")
    else:
        out = ["/"]
    return jsonify({"drives": out, "default": DEFAULT_DIR,
                    "home": os.path.expanduser("~")})


@app.post("/api/pickdir")
def pickdir():
    """Windows'un yerel klasör seçme penceresini açar (sunucu yerelde çalışır)."""
    start = (request.json or {}).get("start") or DEFAULT_DIR
    result = {}

    def run():
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            p = filedialog.askdirectory(initialdir=start if os.path.isdir(start) else None,
                                        title="Çalışma klasörünü seçin", parent=root)
            root.destroy()
            result["path"] = os.path.normpath(p) if p else None
        except Exception as e:  # tkinter yoksa
            result["error"] = str(e)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join()
    if "error" in result:
        return jsonify({"error": "Klasör penceresi açılamadı: " + result["error"]}), 500
    return jsonify({"path": result.get("path")})


@app.get("/api/browse")
def browse():
    path = request.args.get("path") or DEFAULT_DIR
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        return jsonify({"error": f"Klasör bulunamadı: {path}"}), 404
    dirs, files = [], []
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if e.is_dir():
                        if not e.name.startswith((".", "$")):
                            dirs.append({"name": e.name})
                    elif e.name.lower().endswith(DATA_EXT):
                        st = e.stat()
                        files.append({"name": e.name, "size": st.st_size, "mtime": st.st_mtime,
                                      "has_result": _find_result(e.path) is not None,
                                      **_quick_header(e.path)})
                except OSError:
                    pass
    except PermissionError:
        return jsonify({"error": "Erişim izni yok"}), 403
    dirs.sort(key=lambda d: d["name"].lower())
    files.sort(key=lambda f: f["name"].lower())
    parent = os.path.dirname(path) if os.path.dirname(path) != path else None
    return jsonify({"path": path, "parent": parent, "dirs": dirs, "files": files, "sep": os.sep})


@app.post("/api/load")
def load():
    path = request.json.get("path")
    try:
        s = read_dat(path)
    except Exception as e:
        return jsonify({"error": f"Okunamadı: {e}"}), 400
    p = _survey_payload(s)
    p["pseudo"] = _grid_pseudo(p["x"], p["depth"], p["rho"])
    if s.ip is not None and np.all(s.ip > 0):
        p["pseudo_ip"] = _grid_pseudo(p["x"], p["depth"], s.ip)
    elif s.ip is not None:
        p["pseudo_ip"] = None
    p["path"] = path
    p["name"] = os.path.basename(path)
    p["saved"] = _load_result(path)   # kayıtlı ters çözüm sonucu (varsa)
    return jsonify(p)


# ---------------------------------------------------------------- ters çözüm
def _run_job(jid: str, path: str, opts: dict, mask: list):
    job = JOBS[jid]
    try:
        s = read_dat(path)
        keep = np.ones(s.n, bool)
        if mask:
            s, keep = _apply_mask(s, mask)
        valid = {f.name for f in fields(InvOptions)}
        o = InvOptions(**{k: v for k, v in opts.items() if k in valid and v is not None and v != ""})
        job["status"] = "kuruluyor"
        t0 = time.time()
        inv = Inversion(s, o)
        job["inv"] = inv
        job["model"] = _model_payload(inv)
        job["mesh"] = {"nodes": int(inv.fwd.mesh.n), "nx": int(inv.fwd.mesh.nx), "nz": int(inv.fwd.mesh.nz),
                       "k": len(inv.fwd.k), "setup": round(time.time() - t0, 3)}
        job["keep"] = np.where(keep)[0].tolist()
        job["status"] = "çalışıyor"

        def cb(r):
            job["history"].append({"it": r.it, "rms": r.rms, "lam": r.lam, "time": r.time,
                                   "step": r.step, "rho": r.rho, "calc": r.rho_calc})
            job["updated"] = time.time()

        inv.run(cb)
        sens = inv.sensitivity()
        job["sens"] = sens.tolist()
        job["smooth"] = _smooth_model(inv, np.array(job["history"][-1]["rho"]))
        if s.ip is not None:
            r = inv.invert_ip(lam=opts.get("ip_damping") or None)
            if r is not None:
                mm, calc, rms = r
                job["ip"] = {"m": mm.tolist(), "calc": calc.tolist(), "rms": rms}
        final = "iptal" if inv.cancelled else "bitti"
        job["status"] = final   # _save_result bu durumu da kaydeder
        if len(job["history"]) > 1:
            job["status"] = "kaydediliyor"   # istemci dosya yolu hazır olmadan 'bitti' görmesin
            job["file"] = _save_result({**job, "status": final})
        job["status"] = final
    except Exception as e:
        job["status"] = "hata"
        job["error"] = f"{e}"
        job["trace"] = traceback.format_exc()


@app.post("/api/invert")
def invert():
    js = request.json
    jid = uuid.uuid4().hex[:10]
    JOBS[jid] = {"status": "sırada", "history": [], "path": js["path"], "opts": js.get("options", {}),
                 "mask": sorted(int(i) for i in js.get("mask", [])), "created": time.time()}
    th = threading.Thread(target=_run_job, args=(jid, js["path"], js.get("options", {}), js.get("mask", [])),
                          daemon=True)
    th.start()
    return jsonify({"job": jid})


@app.get("/api/job/<jid>")
def job_status(jid):
    job = JOBS.get(jid)
    if not job:
        return jsonify({"error": "iş yok"}), 404
    if request.args.get("lite"):
        # toplu ters çözüm kuyruğu için hafif durum: model/veri dizileri gönderilmez
        h = job["history"]
        return jsonify({"status": job["status"], "error": job.get("error"), "n_hist": len(h),
                        "rms": h[-1]["rms"] if h else None, "rms0": h[0]["rms"] if h else None,
                        "file": job.get("file")})
    since = int(request.args.get("since", 0))
    out = {"status": job["status"], "error": job.get("error"), "mesh": job.get("mesh"),
           "history": job["history"][since:], "n_hist": len(job["history"])}
    if since == 0 or "model_sent" not in job:
        out["model"] = job.get("model")
        out["keep"] = job.get("keep")
    if job["status"] in ("bitti", "iptal"):
        out["sens"] = job.get("sens")
        out["smooth"] = job.get("smooth")
        out["ip"] = job.get("ip")
        out["file"] = job.get("file")
    return jsonify(out)


@app.post("/api/grid")
def grid():
    js = request.json
    g = _grid_pseudo(js["x"], js["z"], js["v"], log=js.get("log", True))
    return jsonify(g)


@app.post("/api/smooth")
def smooth_generic():
    """Herhangi bir blok / çokgen hücreli model için pürüzsüz ızgara."""
    js = request.json
    xr = js.get("xr")
    return jsonify(_smooth_any(js["model"], js["v"], xr=tuple(xr) if xr else None,
                               log=not js.get("linear")))


@app.post("/api/job/<jid>/smooth")
def smooth_iter(jid):
    """Belirli bir iterasyonun yumuşatılmış model ızgarası."""
    job = JOBS.get(jid)
    if not job or not job.get("inv"):
        return jsonify({"error": "iş yok"}), 404
    js = request.json
    vals = np.asarray(js["v"], float)
    return jsonify(_smooth_model(job["inv"], vals, log=not js.get("linear")))


@app.post("/api/job/<jid>/cancel")
def cancel(jid):
    job = JOBS.get(jid)
    if job and job.get("inv"):
        job["inv"].cancelled = True
    return jsonify({"ok": True})


@app.get("/api/job/<jid>/export")
def export(jid):
    job = JOBS.get(jid)
    if not job or not job["history"]:
        return jsonify({"error": "sonuç yok"}), 404
    fmt = request.args.get("fmt", "xyz")
    it = int(request.args.get("it", len(job["history"]) - 1))
    h = job["history"][it]
    m = job["model"]
    name = os.path.splitext(os.path.basename(job["path"]))[0]
    buf = io.StringIO()
    if fmt == "xyz":
        buf.write("x\tderinlik\tozdirenc_ohmm\n")
        for i in range(m["nblocks"]):
            if "cx" in m:   # çokgen hücre: ağırlık merkezi
                x, z = m["cx"][i], m["cz"][i]
            else:
                x, z = 0.5 * (m['x0'][i] + m['x1'][i]), 0.5 * (m['z0'][i] + m['z1'][i])
            buf.write(f"{x:.4f}\t{z:.4f}\t{h['rho'][i]:.4f}\n")
        fn = f"{name}_model_it{it}.xyz"
    elif fmt == "blocks" and "polys" in m:
        # çokgen hücreler: köşe listesi (x1 z1; x2 z2; ...) + değer
        buf.write("hucre,merkez_x,merkez_z,ozdirenc_ohmm,duyarlilik,koseler_x_z\n")
        sens = job.get("sens") or [0] * m["nblocks"]
        for i in range(m["nblocks"]):
            p = m["polys"][i]
            verts = ";".join(f"{p[k]:.4f} {p[k + 1]:.4f}" for k in range(0, len(p), 2))
            buf.write(f"{i},{m['cx'][i]:.4f},{m['cz'][i]:.4f},{h['rho'][i]:.4f},{sens[i]:.5f},\"{verts}\"\n")
        fn = f"{name}_hucreler_it{it}.csv"
    elif fmt == "blocks":
        buf.write("x_sol,x_sag,z_ust,z_alt,ozdirenc_ohmm,duyarlilik\n")
        sens = job.get("sens") or [0] * m["nblocks"]
        for i in range(m["nblocks"]):
            buf.write(f"{m['x0'][i]:.4f},{m['x1'][i]:.4f},{m['z0'][i]:.4f},{m['z1'][i]:.4f},{h['rho'][i]:.4f},{sens[i]:.5f}\n")
        fn = f"{name}_bloklar_it{it}.csv"
    elif fmt == "data":
        # veri her zaman dosyadan (kayıttan yüklenen sonuçlarda bellekte ters çözüm nesnesi yok)
        s = read_dat(job["path"])
        if job.get("mask"):
            s, _ = _apply_mask(s, job["mask"])
        dd = median_depth(s)
        mid = s.midpoints()
        buf.write("A,B,M,N,x_orta,derinlik,olculen,hesaplanan,fark_yuzde\n")
        for i in range(s.n):
            e = (s.rho[i] - h["calc"][i]) / s.rho[i] * 100
            buf.write(f"{s.ax[i]},{s.bx[i]},{s.mx[i]},{s.nx[i]},{mid[i]:.4f},{dd[i]:.4f},{s.rho[i]:.5g},{h['calc'][i]:.5g},{e:.3f}\n")
        fn = f"{name}_veri_it{it}.csv"
    else:
        return jsonify({"error": "bilinmeyen format"}), 400
    return Response(buf.getvalue(), mimetype="text/plain",
                    headers={"Content-Disposition": f'attachment; filename="{fn}"'})


@app.post("/api/save")
def save_to_disk():
    """Sonucu veri dosyasının yanına kaydeder."""
    js = request.json
    job = JOBS.get(js["job"])
    if not job:
        return jsonify({"error": "iş yok"}), 404
    base = os.path.splitext(job["path"])[0]
    out = []
    for fmt, ext in (("xyz", "_model.xyz"), ("data", "_veri.csv")):
        with app.test_request_context(f"/api/job/{js['job']}/export?fmt={fmt}"):
            r = export(js["job"])
            p = base + "_elris2d" + ext
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(r.get_data(as_text=True))
            out.append(p)
    return jsonify({"saved": out})


def main(argv: list[str] | None = None) -> None:
    import argparse
    global DEFAULT_DIR
    ap = argparse.ArgumentParser(prog="elris2d-web", description="ELRIS2D_Web – 2B özdirenç/IP ters çözüm arayüzü")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8765)), help="sunucu portu (8765)")
    ap.add_argument("--dir", help="dosya gezgininin ilk açılacağı klasör")
    ap.add_argument("--no-browser", action="store_true", help="tarayıcıyı otomatik açma")
    ap.add_argument("--version", action="version", version=f"ELRIS2D_Web {__version__}")
    a = ap.parse_args(argv)
    if a.dir:
        DEFAULT_DIR = os.path.abspath(a.dir)
    url = f"http://127.0.0.1:{a.port}"
    print(f"ELRIS2D_Web {__version__} arayüzü: {url}   (kapatmak için Ctrl+C)")
    if not a.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    # yalnızca yerel bilgisayardan erişilir (127.0.0.1)
    app.run(host="127.0.0.1", port=a.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
