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

from . import __version__, __date__, i18n
from .core.datfile import read_dat, write_subset, median_depth, ARRAY_NAMES
from .core.inversion import Inversion, InvOptions
from .core import ceres, qc
from .i18n import tr

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
# Başlangıç klasörü: --dir / ELRIS2D_DIR, yoksa programın başlatıldığı klasör
DEFAULT_DIR = os.environ.get("ELRIS2D_DIR") or os.getcwd()
DATA_EXT = (".dat",)

app = Flask(__name__, static_folder=None)
JOBS: dict[str, dict] = {}
_header_cache: dict[tuple, dict] = {}


# ---------------------------------------------------------------- dil
@app.before_request
def _set_lang():
    """Arayüz, isteklerle dilini bildirir (X-Lang; indirme bağlantılarında ?lang=)."""
    i18n.set_lang(request.headers.get("X-Lang") or request.args.get("lang"))


@app.post("/api/lang")
def save_lang():
    """Seçili dili saklar: exe'nin açılış ekranı bir sonraki açılışta bu dilde olur."""
    i18n.save(request.get_json().get("lang"))
    return jsonify({"lang": i18n.lang})


# ---------------------------------------------------------------- yardımcılar
def _is_num(t: str) -> bool:
    try:
        float(t)
        return True
    except ValueError:
        return False


def _looks_res2dinv(lines: list[str]) -> bool:
    """RES2DINV 2B veri dosyası mı?  2. satır yalnız elektrot aralığı (> 0), 3. satır yalnız
    dizilim tipi (tamsayı) içerir; ardından gelen sözcükler (yorum) serbest, ikinci bir sayı olmaz.
    Böylece model çıktıları (x z ρ sütunları, ör. *_modres.dat) ve RES3DINV dosyaları ayıklanır."""
    if len(lines) < 4:
        return False

    def single(s):
        tok = s.replace(",", " ").replace("\t", " ").split()
        if not tok or not _is_num(tok[0]) or (len(tok) > 1 and _is_num(tok[1])):
            return None
        return float(tok[0])

    unit, arr = single(lines[1]), single(lines[2])
    # 4. satır ölçü sayısı ya da "Remote electrodes included" gibi bir metin olabilir: denetlenmez
    return not (unit is None or arr is None or unit <= 0 or arr != int(arr) or not 1 <= arr <= 15)


def _quick_header(path: str) -> dict:
    """Dosya listesi için hızlı başlık okuma (önbellekli)."""
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = (path, st.st_mtime, st.st_size, i18n.lang)
    if key in _header_cache:
        return _header_cache[key]
    info = {}
    try:
        with open(path, "r", encoding="latin-1", errors="replace") as fh:
            lines = [fh.readline() for _ in range(8)]
        raw = [l.strip() for l in lines]
        lines = [l for l in raw if l]
        if not (_looks_res2dinv(lines) or _looks_res2dinv(raw)):
            info = {"array": "?", "not_data": True}
            _header_cache[key] = info
            return info
        arr = int(float(lines[2].replace(",", " ").split()[0]))
        info["array"] = tr(ARRAY_NAMES[arr]) if arr in ARRAY_NAMES else tr("Tip {}", arr)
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
        "weights": job.get("weights"),
        "mesh": job.get("mesh"), "model": job["model"], "keep": job["keep"],
        "history": [{"it": h["it"], "rms": _g(h["rms"]), "lam": _g(h.get("lam")), "time": _g(h.get("time")),
                     "step": _g(h.get("step")), **({} if h.get("wrms") is None else {"wrms": _g(h["wrms"])}), "rho": [_g(v) for v in h["rho"]],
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
                     "mesh": rec.get("mesh"), "weights": rec.get("weights"), "created": time.time(), "file": p}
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
    if s.err is not None:
        s.err = s.err[keep]
    return s, keep


# ---------------------------------------------------------------- statik
@app.route("/")
def index():
    return send_from_directory(WEB, "index.html")


@app.route("/<path:p>")
def static_files(p):
    return send_from_directory(WEB, p)


# ---------------------------------------------------------------- dosya gezgini
@app.get("/api/about")
def about():
    import platform
    import scipy
    return jsonify({"app": "ELRIS2D_Web", "version": __version__, "date": __date__, "python": platform.python_version(),
                    "numpy": np.__version__, "scipy": scipy.__version__})


_DONE = ("bitti", "iptal", "hata")


@app.post("/api/quit")
def quit_app():
    """Programı kapatır (exe'de terminal penceresi yoktur). Süren ters çözüm varken ``force`` ister.
    JSON gövdesi zorunlu: başka bir web sitesi bu isteği tarayıcı üzerinden gönderemez."""
    js = request.get_json()
    busy = sum(j["status"] not in _DONE for j in list(JOBS.values()))
    if busy and not js.get("force"):
        return jsonify({"error": tr("{} ters çözüm sürüyor", busy), "busy": busy}), 409
    threading.Timer(0.4, _exit).start()        # yanıt tarayıcıya ulaşsın
    return jsonify({"ok": True})


def _exit():
    os._exit(0)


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
    result = _native_dialog("askdirectory", start, title=tr("Çalışma klasörünü seçin"))
    if "error" in result:
        return jsonify({"error": tr("Klasör penceresi açılamadı: ") + result["error"]}), 500
    return jsonify({"path": result.get("path")})


def _native_dialog(kind: str, start: str, **kw) -> dict:
    """tkinter dosya/klasör penceresi (``filedialog.<kind>``): {"path": … ya da None} | {"error": …}."""
    result = {}

    def run():
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            p = getattr(filedialog, kind)(initialdir=start if os.path.isdir(start) else None, parent=root, **kw)
            root.destroy()
            result["path"] = os.path.normpath(p) if p else None
        except Exception as e:  # tkinter yoksa
            result["error"] = str(e)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join()
    return result


def _natural_key(name: str):
    """Doğal sıralama (Windows Gezgini gibi): a1, a2, …, a9, a10; büyük/küçük harf ayrımsız."""
    import re
    # sıra: noktalama/boşlukla başlayan parça < sayı < harf (a.dat, a1.dat, a2.dat, …, a10.dat, ab.dat)
    return [(1, int(t), t) if t.isdigit() else (2 if t.isalpha() else 0, 0, t)
            for t in re.findall(r"\d+|\D", name.casefold())]


@app.get("/api/browse")
def browse():
    path = request.args.get("path") or DEFAULT_DIR
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        return jsonify({"error": tr("Klasör bulunamadı: {}", path)}), 404
    dirs, files, hidden = [], [], []
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if e.is_dir():
                        if not e.name.startswith((".", "$")):
                            dirs.append({"name": e.name})
                    elif e.name.lower().endswith(DATA_EXT):
                        hdr = _quick_header(e.path)
                        if hdr.get("not_data"):        # model çıktısı, 3B veri vb.: listede gösterme
                            hidden.append(e.name)
                            continue
                        st = e.stat()
                        files.append({"name": e.name, "size": st.st_size, "mtime": st.st_mtime,
                                      "has_result": _find_result(e.path) is not None, **hdr})
                except OSError:
                    pass
    except PermissionError:
        return jsonify({"error": tr("Erişim izni yok")}), 403
    dirs.sort(key=lambda d: _natural_key(d["name"]))
    files.sort(key=lambda f: _natural_key(f["name"]))
    parent = os.path.dirname(path) if os.path.dirname(path) != path else None
    hidden.sort(key=_natural_key)
    return jsonify({"path": path, "parent": parent, "dirs": dirs, "files": files, "hidden": hidden, "sep": os.sep})


@app.post("/api/load")
def load():
    path = request.json.get("path")
    try:
        s = read_dat(path)
    except Exception as e:
        return jsonify({"error": tr("Okunamadı: {}", e)}), 400
    p = _survey_payload(s)
    p["pseudo"] = _grid_pseudo(p["x"], p["depth"], p["rho"])
    if s.ip is not None and np.all(s.ip > 0):
        p["pseudo_ip"] = _grid_pseudo(p["x"], p["depth"], s.ip)
    elif s.ip is not None:
        p["pseudo_ip"] = None
    p["ceres"] = _report_payload(ceres.load(path, s))     # CERES ölçüm raporu (<ad>.txt), varsa
    p["path"] = path
    p["name"] = os.path.basename(path)
    p["saved"] = _load_result(path)   # kayıtlı ters çözüm sonucu (varsa)
    return jsonify(p)


def _list(a, digits=6):
    """JSON listesi; sonlu olmayan değer null."""
    return [None if not np.isfinite(v) else float(f"{v:.{digits}g}") for v in np.asarray(a, float)]


def _report_payload(rep):
    if rep is None:
        return None
    return {"name": os.path.basename(rep.path), "matched": rep.matched, "err": _list(rep.err),
            **{k: _list(rep.values[k]) for k in ("snr", "dv", "i", "vout", "rc")}}


@app.post("/api/qc")
def data_check():
    """Veri hazırlama penceresi: şüpheli ölçüler ve elektrotlar (öneri; hiçbir şey çıkarılmaz)."""
    js = request.json
    try:
        s = read_dat(js["path"])
        if s.n != js.get("n", s.n):
            return jsonify({"error": tr("veri dosyası açıldıktan sonra değişmiş; dosyayı yeniden açın")}), 409
        r = qc.check(s, ceres.load(js["path"], s), js.get("mask", []), js.get("limits"))
    except Exception as e:
        return jsonify({"error": tr("Okunamadı: {}", e)}), 400
    el = r["electrodes"]
    return jsonify({"levels": [{**v, "idx": v["idx"].tolist()} for v in r["levels"]],
                    "dev": _list(r["dev"], 4), "k": _list(r["k"], 4), "rep": _list(r["rep"], 4),
                    "flags": {k: v.tolist() for k, v in r["flags"].items()}, "suspect": r["suspect"].tolist(),
                    "electrodes": {**{k: el[k].tolist() for k in ("x", "nc", "np", "sc", "sp")}, "rc": _list(el["rc"]),
                                   "bad": el["bad"]},
                    "limits": r["limits"], "defaults": qc.DEFAULTS})


@app.post("/api/savecopy")
def save_copy():
    """Ayıklanmış verinin .dat kopyasını yazar. ``path`` verilmezse kaydetme penceresi açılır."""
    js = request.json
    src, mask = js["src"], js.get("mask", [])
    base, ext = os.path.splitext(os.path.basename(src))
    ext = ext or ".dat"
    try:
        if read_dat(src).n != js.get("n"):
            return jsonify({"error": tr("veri dosyası açıldıktan sonra değişmiş; dosyayı yeniden açın")}), 409
    except Exception as e:
        return jsonify({"error": tr("Okunamadı: {}", e)}), 400
    path = js.get("path")
    if not path:
        r = _native_dialog("asksaveasfilename", os.path.dirname(src), title=tr("Ayıklanmış verinin kopyasını kaydet"),
                           defaultextension=ext, initialfile=tr("{}_ayiklanmis{}", base, ext),
                           filetypes=[(tr("Veri dosyası"), "*.dat")])
        if "error" in r:
            return jsonify({"error": tr("Kaydetme penceresi açılamadı: ") + r["error"]}), 500
        path = r.get("path")
        if not path:
            return jsonify({"path": None})
    if not path.lower().endswith(DATA_EXT):
        path += ".dat"
        if os.path.exists(path):          # pencere bu adı sormadı: sessizce üzerine yazma
            return jsonify({"error": tr("{} zaten var; adı uzantısıyla birlikte seçin", os.path.basename(path))}), 409
    try:
        rep = ceres.load(src, read_dat(src))
        n = write_subset(src, path, mask)
    except (OSError, ValueError) as e:
        return jsonify({"error": tr("kaydedilemedi: {}", e)}), 400
    out = {"path": path, "n": n}
    if rep:                               # raporun kopyası: ağırlıklandırma yeni dosyada da kullanılabilsin
        try:
            out["report"] = ceres.write_subset(rep, path, [int(i) for i in mask])
        except OSError:
            out["report"] = None
    return jsonify(out)


# ---------------------------------------------------------------- ters çözüm
def _run_job(jid: str, path: str, opts: dict, mask: list):
    job = JOBS[jid]
    try:
        s = read_dat(path)
        valid = {f.name for f in fields(InvOptions)}
        o = InvOptions(**{k: v for k, v in opts.items() if k in valid and v is not None and v != ""})
        if o.weighting == "ceres":
            rep = ceres.load(path, s)
            s.err = rep.err if rep else None
        keep = np.ones(s.n, bool)
        if mask:
            s, keep = _apply_mask(s, mask)
        nbad = int(np.sum(~(s.rho > 0)))
        if nbad:
            raise ValueError(tr("{} veride görünür özdirenç sıfır ya da negatif; çözülemez. Veri hazırlama penceresinden (P) çıkarın.", nbad))
        job["status"] = "kuruluyor"
        t0 = time.time()
        inv = Inversion(s, o)
        job["inv"] = inv
        if o.weighting == "ceres" and inv.w is not None:      # rapor yoksa eşit ağırlık kullanılır
            job["weights"] = {"min": float(inv.w.min()), "max": float(inv.w.max()),
                              "err": float(np.nanmedian(s.err)), "floor": float(o.err_floor)}
        job["model"] = _model_payload(inv)
        job["mesh"] = {"nodes": int(inv.fwd.mesh.n), "nx": int(inv.fwd.mesh.nx), "nz": int(inv.fwd.mesh.nz),
                       "k": len(inv.fwd.k), "setup": round(time.time() - t0, 3)}
        job["keep"] = np.where(keep)[0].tolist()
        job["status"] = "çalışıyor"

        def cb(r):
            job["history"].append({"it": r.it, "rms": r.rms, "lam": r.lam, "time": r.time,
                                   "step": r.step, "rho": r.rho, "calc": r.rho_calc,
                                   **({} if r.wrms is None else {"wrms": r.wrms})})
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
        return jsonify({"error": tr("iş yok")}), 404
    if request.args.get("lite"):
        # toplu ters çözüm kuyruğu için hafif durum: model/veri dizileri gönderilmez
        h = job["history"]
        return jsonify({"status": job["status"], "error": job.get("error"), "n_hist": len(h),
                        "rms": h[-1]["rms"] if h else None, "rms0": h[0]["rms"] if h else None,
                        "weights": job.get("weights"), "file": job.get("file")})
    since = int(request.args.get("since", 0))
    out = {"status": job["status"], "error": job.get("error"), "mesh": job.get("mesh"),
           "weights": job.get("weights"), "history": job["history"][since:], "n_hist": len(job["history"])}
    if since == 0 or "model_sent" not in job:
        out["model"] = job.get("model")
        out["keep"] = job.get("keep")
    if job["status"] in ("bitti", "iptal"):
        out["sens"] = job.get("sens")
        out["smooth"] = job.get("smooth")
        out["ip"] = job.get("ip")
        out["file"] = job.get("file")
    return jsonify(out)


@app.post("/api/modelinfo")
def model_info():
    """Ters çözüm yapmadan model ızgarasının boyutu (sıklık ayarı önizlemesi)."""
    js = request.json
    try:
        s = read_dat(js["path"])
        if js.get("mask"):
            s, _ = _apply_mask(s, js["mask"])
        valid = {f.name for f in fields(InvOptions)}
        o = InvOptions(**{k: v for k, v in (js.get("options") or {}).items() if k in valid and v is not None and v != ""})
        from .core.fwd import make_model
        m = make_model(s, dict(first_layer=o.first_layer, first_layer_factor=o.first_layer_factor,
                               layer_factor=o.layer_factor, depth_factor=o.depth_factor, half_width=o.half_width,
                               max_block_ratio=o.max_block_ratio, trapezoid=o.trapezoid, cell_kind=o.cell_kind,
                               density=o.density))
        th = np.diff(np.concatenate([[0.0], m.layer_depths]))
        out = {"cells": int(m.nblocks), "n": int(s.n), "layers": int(len(m.layer_depths)),
               "cols": int(len(m.col_edges) - 1), "t1": float(th[0]), "zmax": float(m.layer_depths[-1]),
               "unit": float(s.unit), "kind": o.cell_kind}
        if m.cells is not None:
            out["cols"] = None
        return jsonify(out)
    except Exception as e:
        return jsonify({"error": str(e)}), 400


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
        return jsonify({"error": tr("iş yok")}), 404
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
        return jsonify({"error": tr("sonuç yok")}), 404
    fmt = request.args.get("fmt", "xyz")
    it = int(request.args.get("it", len(job["history"]) - 1))
    h = job["history"][it]
    m = job["model"]
    name = os.path.splitext(os.path.basename(job["path"]))[0]
    buf = io.StringIO()
    if fmt == "xyz":
        buf.write(tr("x\tderinlik\tozdirenc_ohmm\n"))
        for i in range(m["nblocks"]):
            if "cx" in m:   # çokgen hücre: ağırlık merkezi
                x, z = m["cx"][i], m["cz"][i]
            else:
                x, z = 0.5 * (m['x0'][i] + m['x1'][i]), 0.5 * (m['z0'][i] + m['z1'][i])
            buf.write(f"{x:.4f}\t{z:.4f}\t{h['rho'][i]:.4f}\n")
        fn = f"{name}_model_it{it}.xyz"
    elif fmt == "blocks" and "polys" in m:
        # çokgen hücreler: köşe listesi (x1 z1; x2 z2; ...) + değer
        buf.write(tr("hucre,merkez_x,merkez_z,ozdirenc_ohmm,duyarlilik,koseler_x_z\n"))
        sens = job.get("sens") or [0] * m["nblocks"]
        for i in range(m["nblocks"]):
            p = m["polys"][i]
            verts = ";".join(f"{p[k]:.4f} {p[k + 1]:.4f}" for k in range(0, len(p), 2))
            buf.write(f"{i},{m['cx'][i]:.4f},{m['cz'][i]:.4f},{h['rho'][i]:.4f},{sens[i]:.5f},\"{verts}\"\n")
        fn = tr("{}_hucreler_it{}.csv", name, it)
    elif fmt == "blocks":
        buf.write(tr("x_sol,x_sag,z_ust,z_alt,ozdirenc_ohmm,duyarlilik\n"))
        sens = job.get("sens") or [0] * m["nblocks"]
        for i in range(m["nblocks"]):
            buf.write(f"{m['x0'][i]:.4f},{m['x1'][i]:.4f},{m['z0'][i]:.4f},{m['z1'][i]:.4f},{h['rho'][i]:.4f},{sens[i]:.5f}\n")
        fn = tr("{}_bloklar_it{}.csv", name, it)
    elif fmt == "data":
        # veri her zaman dosyadan (kayıttan yüklenen sonuçlarda bellekte ters çözüm nesnesi yok)
        s = read_dat(job["path"])
        if job.get("mask"):
            s, _ = _apply_mask(s, job["mask"])
        dd = median_depth(s)
        mid = s.midpoints()
        buf.write(tr("A,B,M,N,x_orta,derinlik,olculen,hesaplanan,fark_yuzde\n"))
        for i in range(s.n):
            e = (s.rho[i] - h["calc"][i]) / s.rho[i] * 100
            buf.write(f"{s.ax[i]},{s.bx[i]},{s.mx[i]},{s.nx[i]},{mid[i]:.4f},{dd[i]:.4f},{s.rho[i]:.5g},{h['calc'][i]:.5g},{e:.3f}\n")
        fn = tr("{}_veri_it{}.csv", name, it)
    else:
        return jsonify({"error": tr("bilinmeyen format")}), 400
    return Response(buf.getvalue(), mimetype="text/plain",
                    headers={"Content-Disposition": f'attachment; filename="{fn}"'})


@app.post("/api/save")
def save_to_disk():
    """Sonucu veri dosyasının yanına kaydeder."""
    js = request.json
    job = JOBS.get(js["job"])
    if not job:
        return jsonify({"error": tr("iş yok")}), 404
    base = os.path.splitext(job["path"])[0]
    out = []
    for fmt, ext in (("xyz", "_model.xyz"), ("data", tr("_veri.csv"))):
        with app.test_request_context(f"/api/job/{js['job']}/export?fmt={fmt}"):
            r = export(js["job"])
            p = base + "_elris2d" + ext
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(r.get_data(as_text=True))
            out.append(p)
    return jsonify({"saved": out})


# ---------------------------------------------------------------- harita / 3B (hat konumları)
VOLS: dict[str, dict] = {}


def _read_record(data_path: str) -> dict | None:
    import json
    p = _find_result(data_path)
    if not p:
        return None
    try:
        with open(p, encoding="utf-8") as fh:
            rec = json.load(fh)
    except (OSError, ValueError):
        return None
    if rec.get("format") != "ELRIS2D_Web result" or not rec.get("history"):
        return None
    try:
        st = os.stat(data_path)
        d = rec.get("data", {})
        rec["_stale"] = d.get("size") != st.st_size or abs(d.get("mtime", 0) - st.st_mtime) > 2
    except OSError:
        rec["_stale"] = False
    rec["_file"] = p
    return rec


def _line_info(path: str) -> dict:
    from .core.geo import read_loc, loc_path_for
    out = {"path": path, "name": os.path.basename(path)}
    try:
        s = read_dat(path)
        el = np.sort(s.electrodes()[:, 0])
        out.update(n_el=int(len(el)), spacing=float(s.unit), x0=float(el[0]), x1=float(el[-1]),
                   doi=float(np.nanmax(median_depth(s))))
    except Exception as e:
        out["error"] = tr("okunamadı: {}", e)
        return out
    lp = loc_path_for(path)
    out["loc_path"] = lp
    if os.path.isfile(lp):
        try:
            L = read_loc(lp)
            out["loc"] = {"start": L.start.tolist(), "end": L.end.tolist(), "length": L.length,
                          "azimuth": L.azimuth, "points": int(len(L.points)),
                          "per_electrode": bool(len(L.points) == out["n_el"] and len(L.points) > 2)}
        except Exception as e:
            out["loc_error"] = str(e)
    rec = _read_record(path)
    if rec:
        h = rec["history"][-1]
        out["result"] = {"rms": h.get("rms"), "iters": len(rec["history"]) - 1, "stale": rec["_stale"],
                         "saved": rec.get("saved"), "kind": (rec.get("model") or {}).get("kind", "rect")}
    return out


def _line_grid(path: str):
    """Kayıtlı ters çözüm modelini düzenli x–derinlik ızgarasına alır ve .loc ile
    (doğu, kuzey)'ye taşır."""
    from .core.geo import read_loc, loc_path_for, LineGrid, coverage_margin
    s = read_dat(path)
    el = np.sort(s.electrodes()[:, 0])
    rec = _read_record(path)
    if not rec:
        raise ValueError(tr("kayıtlı ters çözüm sonucu yok"))
    L = read_loc(loc_path_for(path))
    g = _smooth_any(rec["model"], rec["history"][-1]["rho"], xr=(float(el[0]), float(el[-1])))
    G = np.asarray(g["log10"], float).reshape(g["nz"], g["nx"])
    gx = np.linspace(g["x0"], g["x1"], g["nx"])
    gz = np.linspace(g["z0"], g["z1"], g["nz"])
    # hat boyunca ~ elektrot aralığının 1/4'ü kadar örnek yeter
    keep = max(1, int(round(g["nx"] / max(4 * (len(el) - 1), 2))))
    gx, G = gx[::keep], G[:, ::keep]
    use, doi = np.ones(s.n, bool), median_depth(s)
    use[[i for i in rec.get("mask") or [] if 0 <= i < s.n]] = False
    zb = float(rec["model"].get("zb") or gz[-1])
    M = coverage_margin(gx, gz, s.midpoints()[use], doi[use], float(el[0]), float(el[-1]), zb)
    return LineGrid(os.path.splitext(os.path.basename(path))[0], L.positions(gx, el), gz, G,
                    L.positions(el, el), rec["history"][-1].get("rms"), M), float(np.nanmax(doi))


def _b64(a) -> str:
    import base64
    return base64.b64encode(np.ascontiguousarray(a, dtype="<f4").tobytes()).decode("ascii")


@app.post("/api/geo/lines")
def geo_lines():
    paths = request.json.get("paths", [])
    return jsonify({"lines": [_line_info(p) for p in paths]})


@app.post("/api/geo/genloc")
def geo_genloc():
    """Şerit metre / pusula ile kurulan arazi: tek bir başlangıç noktası, azimut ve hat
    aralığından her hat için .loc dosyası yazar (listedeki sırayla; ilk hat başlangıçta)."""
    from .core.geo import generate_positions, write_loc, loc_path_for
    js = request.json
    paths = js.get("paths", [])
    try:
        origin = (float(js.get("x", 0)), float(js.get("y", 0)))
        az, sp = float(js.get("azimuth", 90)), float(js.get("line_spacing", 0))
    except (TypeError, ValueError):
        return jsonify({"error": tr("başlangıç, azimut ve hat aralığı sayı olmalı")}), 400
    side = "left" if js.get("side") == "left" else "right"
    overwrite = bool(js.get("overwrite"))
    written, skipped, errors = [], [], []
    for i, p in enumerate(paths):
        lp = loc_path_for(p)
        if os.path.exists(lp) and not overwrite:
            skipped.append(os.path.basename(lp))
            continue
        try:
            el = read_dat(p).electrodes()[:, 0]
            pos = generate_positions(el, origin=origin, azimuth_deg=az, line_index=i, line_spacing=sp, side=side)
            write_loc(lp, pos, tr("ELRIS2D_Web: başlangıç ({:g}, {:g}), azimut {:g}°, hat {}, aralık {:g} m ({})", *origin, az,
                                  i + 1, sp, tr("sağ") if side == "right" else tr("sol")))
            written.append(os.path.basename(lp))
        except Exception as e:
            errors.append(f"{os.path.basename(p)}: {e}")
    return jsonify({"written": written, "skipped": skipped, "errors": errors})


@app.post("/api/geo/volume")
def geo_volume():
    from .core.geo import build_volume
    js = request.json
    lines, skipped, dois = [], [], []
    for p in js.get("paths", []):
        try:
            lg, doi = _line_grid(p)
            lines.append(lg); dois.append(doi)
        except Exception as e:
            skipped.append(f"{os.path.basename(p)}: {e}")
    if not lines:
        return jsonify({"error": tr("kullanılabilir hat yok (her hat için .loc ve kayıtlı ters çözüm gerekli)"),
                        "skipped": skipped}), 400

    def num(k):
        v = js.get(k)
        try:
            return float(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None
    n_levels = int(num("n_levels") or 20)
    n_levels = max(2, min(n_levels, 80))
    zmax = num("zmax") or min(dois)
    zmax = min(zmax, min(float(l.depth[-1]) for l in lines))
    depths = np.linspace(zmax / n_levels, zmax, n_levels)
    try:
        V = build_volume(lines, depths=depths, step=num("step"), halfwidth=num("halfwidth"))
    except Exception as e:
        return jsonify({"error": str(e), "skipped": skipped}), 400
    return jsonify({**_register_volume(V, [l.name for l in lines], [l.rms for l in lines]), "skipped": skipped})


def _register_volume(V, names, rms) -> dict:
    """Hacmi belleğe alır ve tarayıcıya gönderilecek içeriği döndürür."""
    vid = uuid.uuid4().hex[:10]
    VOLS[vid] = {"vol": V, "created": time.time(), "lines": names, "rms": rms}
    for k in sorted(VOLS, key=lambda q: VOLS[q]["created"])[:-6]:   # bellekte son 6 hacim
        VOLS.pop(k, None)
    ox, oy = float(V.x[0]), float(V.y[0])
    fin = V.log10[np.isfinite(V.log10)]
    return {
        "id": vid, "origin": [ox, oy], "step": float(V.x[1] - V.x[0]) if len(V.x) > 1 else 1.0,
        "nx": len(V.x), "ny": len(V.y), "nz": len(V.z), "depths": V.z.tolist(),
        "halfwidth": V.halfwidth, "data": _b64(V.log10),
        "cover": None if V.margin is None else _b64(V.margin),
        "range": [float(np.percentile(fin, 2)), float(np.percentile(fin, 98))] if fin.size else [0, 3],
        "minmax": [float(fin.min()), float(fin.max())] if fin.size else [0, 3],
        "traces": [{"name": n, "xy": (np.asarray(P) - [ox, oy]).round(3).tolist()} for n, P in V.traces],
        "rms": rms, "skipped": [], "lines": names,
    }


def _vol_types():
    return [(tr("ELRIS2D hacim dosyası"), "*.elris3d"), (tr("Tüm dosyalar"), "*.*")]


@app.post("/api/geo/savevol")
def geo_savevol():
    """Hacmi .elris3d dosyasına yazar. ``path`` verilmezse kaydetme penceresi açılır."""
    from .core.geo import save_volume, VOLUME_EXT
    js = request.json
    rec = VOLS.get(js.get("id"))
    if not rec:
        return jsonify({"error": tr("hacim bulunamadı; yeniden oluşturun")}), 404
    path = js.get("path")
    if not path:
        r = _native_dialog("asksaveasfilename", js.get("start") or DEFAULT_DIR, title=tr("Hacmi kaydet"),
                           defaultextension=VOLUME_EXT, initialfile=js.get("name") or tr("hacim") + VOLUME_EXT,
                           filetypes=_vol_types()[:1])
        if "error" in r:
            return jsonify({"error": tr("Kaydetme penceresi açılamadı: ") + r["error"]}), 500
        path = r.get("path")
        if not path:
            return jsonify({"path": None})
    if not path.lower().endswith(VOLUME_EXT):
        path += VOLUME_EXT
        if os.path.exists(path):          # pencere bu adı sormadı: sessizce üzerine yazma
            return jsonify({"error": tr("{} zaten var; adı uzantısıyla birlikte seçin", os.path.basename(path))}), 409
    view = js.get("view")
    try:
        save_volume(path, rec["vol"], {"program": f"ELRIS2D_Web {__version__}",
                                       "saved": time.strftime("%Y-%m-%d %H:%M:%S"),
                                       "lines": rec["lines"], "rms": rec["rms"],
                                       "view": view if isinstance(view, dict) else {}})
    except OSError as e:
        return jsonify({"error": tr("kaydedilemedi: {}", e)}), 500
    return jsonify({"path": path, "size": os.path.getsize(path)})


@app.post("/api/geo/openvol")
def geo_openvol():
    """Kayıtlı .elris3d hacmini açar (.dat/.loc/sonuç dosyaları gerekmez)."""
    from .core.geo import load_volume
    js = request.json
    path = js.get("path")
    if not path:
        r = _native_dialog("askopenfilename", js.get("start") or DEFAULT_DIR, title=tr("Hacim aç"), filetypes=_vol_types())
        if "error" in r:
            return jsonify({"error": tr("Dosya penceresi açılamadı: ") + r["error"]}), 500
        path = r.get("path")
        if not path:
            return jsonify({"path": None})
    try:
        V, meta = load_volume(path)
    except (OSError, ValueError) as e:
        return jsonify({"error": str(e)}), 400
    names = meta.get("lines") or [n for n, _ in V.traces]
    return jsonify({**_register_volume(V, names, meta.get("rms") or []),
                    "path": path, "saved": meta.get("saved"), "view": meta.get("view") or {}})


@app.post("/api/geo/iso")
def geo_iso():
    from .core.geo import isosurface
    js = request.json
    rec = VOLS.get(js.get("id"))
    if not rec:
        return jsonify({"error": tr("hacim bulunamadı; yeniden oluşturun")}), 404
    V = rec["vol"]
    x, y = V.x - V.x[0], V.y - V.y[0]
    out = []
    for lev in js.get("levels", []):
        try:
            lev = float(lev)
        except (TypeError, ValueError):
            continue
        if lev <= 0:
            continue
        T = isosurface(V.log10, x, y, V.z, np.log10(lev))
        if len(T) > 400_000:                       # tarayıcıyı boğmasın
            T = T[np.linspace(0, len(T) - 1, 400_000).astype(int)]
        out.append({"level": lev, "n": int(len(T)), "tris": _b64(T.reshape(-1))})
    return jsonify({"surfaces": out})


@app.post("/api/geo/band")
def geo_band():
    """Alt–üst özdirenç sınırları arasında kalan hacmin yüzeyi; sınır yoksa bütün hacmin dış yüzeyi."""
    from .core.geo import band_surface
    js = request.json
    rec = VOLS.get(js.get("id"))
    if not rec:
        return jsonify({"error": tr("hacim bulunamadı; yeniden oluşturun")}), 404
    try:
        lo, hi = (np.log10(float(js[k])) if js.get(k) not in (None, "") and float(js[k]) > 0 else None for k in ("lo", "hi"))
    except (TypeError, ValueError):
        return jsonify({"error": tr("eşik sınırları sayı olmalı")}), 400
    V = rec["vol"]
    x, y, z, vol = V.x - V.x[0], V.y - V.y[0], V.z, V.log10
    mar = np.zeros_like(vol) if V.margin is None else V.margin
    for _ in range(4):
        T = band_surface(vol, x, y, z, lo, hi, (mar,))
        if len(T) <= 700_000:
            break
        x, y, vol, mar = x[::2], y[::2], vol[:, ::2, ::2], mar[:, ::2, ::2]     # çok büyük hacim: seyrelt
    return jsonify({"n": int(len(T)), "data": _b64(T.reshape(-1))})


@app.get("/api/geo/export/<vid>")
def geo_export(vid):
    rec = VOLS.get(vid)
    if not rec:
        return jsonify({"error": tr("hacim bulunamadı")}), 404
    V = rec["vol"]
    Z, Y, X = np.meshgrid(V.z, V.y, V.x, indexing="ij")
    ok = np.isfinite(V.log10)
    buf = io.StringIO()
    buf.write(tr("x_dogu,y_kuzey,derinlik,ozdirenc_ohmm\n"))
    for a, b, c, d in zip(X[ok], Y[ok], Z[ok], 10 ** V.log10[ok]):
        buf.write(f"{a:.3f},{b:.3f},{c:.3f},{d:.5g}\n")
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": tr("attachment; filename=elris2d_hacim.csv")})


def _listening(port: int) -> bool:
    import socket
    with socket.socket() as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _same_app(port: int) -> bool:
    """Bu portta programın aynı sürümü mü çalışıyor?"""
    import json
    import urllib.request
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/about", timeout=3) as r:
            d = json.load(r)
        return d.get("app") == "ELRIS2D_Web" and d.get("version") == __version__
    except Exception:
        return False


def _pick_port(port: int | None) -> tuple[int, bool]:
    """(port, zaten açık mı). Port verilmemişse ve 8765 başka bir programdaysa (ya da eski sürümdeyse)
    8770–8789 arasından boş olan seçilir."""
    first = port or int(os.environ.get("PORT", 8765))
    for p in [first] if port else [first, *range(8770, 8790)]:
        if not _listening(p):
            return p, False
        if _same_app(p):
            return p, True
    raise SystemExit(tr("Port {} başka bir program tarafından kullanılıyor; --port ile başka bir port seçin.", first))


def main(argv: list[str] | None = None, on_ready=None) -> None:
    """``on_ready``: sunucu istek almaya hazır olunca bir kez çağrılır (exe başlatıcısı kullanır)."""
    import argparse
    global DEFAULT_DIR
    ap = argparse.ArgumentParser(prog="elris2d-web", description=tr("ELRIS2D_Web – 2B özdirenç/IP ters çözüm arayüzü"))
    ap.add_argument("--port", type=int, help=tr("sunucu portu (8765)"))
    ap.add_argument("--dir", help=tr("dosya gezgininin ilk açılacağı klasör"))
    ap.add_argument("--no-browser", action="store_true", help=tr("tarayıcıyı otomatik açma"))
    ap.add_argument("--version", action="version", version=f"ELRIS2D_Web {__version__}")
    a = ap.parse_args(argv)
    if a.dir:
        DEFAULT_DIR = os.path.abspath(a.dir)
    port, running = _pick_port(a.port)
    url = f"http://127.0.0.1:{port}"
    if running:                            # ikinci sunucu açma: çalışan programın sayfasını göster
        print(tr("ELRIS2D_Web zaten çalışıyor: {}", url))
        if not a.no_browser:
            webbrowser.open(url)
        return
    print(tr("ELRIS2D_Web {} arayüzü: {}   (kapatmak için Ctrl+C)", __version__, url))

    def ready():
        for _ in range(300):
            if _listening(port):
                break
            time.sleep(0.1)
        if not a.no_browser:
            webbrowser.open(url)
        if on_ready:
            on_ready()
    threading.Thread(target=ready, daemon=True).start()
    # yalnızca yerel bilgisayardan erişilir (127.0.0.1)
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
