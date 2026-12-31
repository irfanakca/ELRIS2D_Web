"""CERES ölçüm raporu (``<ad>.txt``): .dat dosyasında bulunmayan ölçüm bilgileri.

CERES cihazı her ölçüm için .dat dosyasının yanına aynı adla bir metin raporu yazar. Satırlarında gerilim (dV),
akım (I), SNR, tekrar sapması (STD), SNR'den türetilmiş belirsizlik (STD_SNR) ve akım devresi direnci (RC) bulunur.
``load`` raporu bulur, ölçüleri .dat ile eşler; rapor yoksa ya da başka bir ölçüme aitse ``None`` döndürür.
"""
from __future__ import annotations

import os
import re
from collections import defaultdict, deque
from dataclasses import dataclass

import numpy as np

from .datfile import Survey

# rapordaki sütun -> alan adı (birim ayraçları atılmış)
_COLS = {"No": "no", "C1": "c1", "C2": "c2", "P1": "p1", "P2": "p2", "n": "n", "a": "a", "k": "k", "dV": "dv", "SP": "sp",
         "I": "i", "Vout": "vout", "SNR": "snr", "STD": "std", "STD_SNR": "std_snr", "Pow": "pow", "RC": "rc"}
FIELDS = ("n", "a", "dv", "sp", "i", "vout", "snr", "std", "std_snr", "rc")
COPY_MARK = "Edited copy (ELRIS2D_Web)"
MAX_SIZE = 50_000_000


@dataclass
class Report:
    path: str
    matched: int            # .dat ölçülerinden kaçı raporda bulundu
    row: np.ndarray         # her ölçünün rapordaki satır sırası (-1: yok)
    values: dict            # alan -> her ölçü için değer (NaN: yok)
    lines: list             # rapor satırlarının dosyadaki yerleri

    @property
    def err(self) -> np.ndarray:
        """Ölçü hatası (%): tekrar sapması (STD), yoksa SNR'den türetilmiş belirsizlik (STD_SNR)."""
        return np.where(np.isfinite(self.values["std"]), self.values["std"], self.values["std_snr"])


def report_path(dat: str) -> str:
    return os.path.splitext(dat)[0] + ".txt"


def _read_lines(path: str) -> list[str] | None:
    try:
        if os.path.getsize(path) > MAX_SIZE:
            return None
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as fh:
            head = fh.read(2000).upper()
            if "CERES" not in head or "MEASUREMENT REPORT" not in head:
                return None
            fh.seek(0)
            return fh.read().splitlines(keepends=True)
    except OSError:
        return None


def _parse(lines: list[str]):
    """(alan -> değerler, satır yerleri). Sütunlar sağa dayalı; boş hücre olabildiğinden değer, bitişi en yakın
    başlığa bağlanır."""
    head = next((i for i, ln in enumerate(lines) if ln.split()[:5] == ["No", "C1", "C2", "P1", "P2"]), None)
    if head is None:
        return None
    ends, names = [], []
    for m in re.finditer(r"\S+", lines[head]):
        t = m.group()
        ends.append(m.end())
        names.append("rho" if re.match(r"(ρ|ro|rho|\ufffd)", t) else _COLS.get(t.split("(")[0], ""))
    ends = np.array(ends)
    if not {"c1", "c2", "p1", "p2", "rho"} <= set(names):
        return None
    rows, where = [], []
    for k in range(head + 1, len(lines)):
        if not re.match(r"\s*\d+\s+\d+\s", lines[k]):
            continue
        rec = {}
        for m in re.finditer(r"\S+", lines[k].rstrip("\r\n")):
            name = names[int(np.argmin(np.abs(ends - m.end())))]
            try:
                rec[name] = float(m.group())
            except ValueError:
                pass
        if {"c1", "c2", "p1", "p2", "rho"} <= rec.keys():
            rows.append(rec)
            where.append(k)
    if not rows:
        return None
    val = {f: np.array([r.get(f, np.nan) for r in rows]) for f in set(names) - {""} | set(FIELDS)}
    return val, where


def _match(s: Survey, v: dict) -> np.ndarray:
    """Her .dat ölçüsünün rapordaki sırası: elektrot numaraları ve görünür özdirenç birlikte tutmalı."""
    same = lambda a, b: np.abs(a - b) <= 1e-3 * np.maximum(np.abs(a), np.abs(b)) + 0.006
    n = len(v["c1"])
    pos = np.column_stack([s.ax, s.bx, s.mx, s.nx]) / s.unit
    num = np.column_stack([v["c1"], v["c2"], v["p1"], v["p2"]])
    num = np.where(num > 0, num, np.nan)                        # 0: uzak elektrot
    best = np.full(s.n, -1)
    for shift in (0.0, float(np.nanmin(pos) - np.nanmin(num) + 1)):
        table = defaultdict(deque)
        for j in range(n):
            table[tuple(np.nan_to_num(num[j], nan=0).astype(int))].append(j)
        row = np.full(s.n, -1)
        el = np.nan_to_num(np.round(pos - shift) + 1, nan=0).astype(int)
        for i in range(s.n):
            q = table.get(tuple(el[i]))
            hit = next((j for j in q if same(v["rho"][j], s.rho[i])), None) if q else None
            if hit is not None:
                row[i] = hit
                q.remove(hit)
        if (row >= 0).sum() > (best >= 0).sum():
            best = row
        if (best >= 0).all():
            break
    # elektrot numaraları farklı düzende olabilir: sayı ve bütün değerler sırayla aynıysa sıraya güven
    if not (best >= 0).all() and n == s.n and np.all(same(v["rho"], s.rho)):
        best = np.arange(n)
    return best


def load(dat: str, s: Survey) -> Report | None:
    """``dat`` dosyasının raporu; ölçülerin en az yarısı eşleşmezse (başka bir ölçümün raporu) ``None``."""
    p = report_path(dat)
    lines = _read_lines(p)
    got = _parse(lines) if lines else None
    if got is None or not s.n:
        return None
    v, where = got
    row = _match(s, v)
    ok = row >= 0
    if ok.sum() * 2 < s.n:
        return None
    values = {f: np.where(ok, v[f][np.maximum(row, 0)], np.nan) for f in FIELDS}
    return Report(p, int(ok.sum()), row, values, where)


def write_subset(rep: Report, dst_dat: str, removed) -> str | None:
    """Ayıklanmış .dat kopyasının yanına raporun aynı ölçüleri içeren kopyasını yazar.
    O adda bu programın yazmadığı bir dosya varsa dokunmaz ve ``None`` döndürür."""
    dst = report_path(dst_dat)
    if os.path.exists(dst):
        old = _read_lines(dst)
        if os.path.samefile(dst, rep.path) or not old or not any(COPY_MARK in ln for ln in old[:8]):
            return None
    lines = _read_lines(rep.path)
    if not lines:
        return None
    drop = {rep.lines[rep.row[i]] for i in removed if rep.row[i] >= 0}
    left = len(rep.lines) - len(drop)
    eol = "\r\n" if lines[0].endswith("\r\n") else "\n"
    out, marked = [], any(COPY_MARK in ln for ln in lines[:8])
    for k, ln in enumerate(lines):
        if k in drop:
            continue
        if re.match(r"Measured\s*:", ln):
            ln = re.sub(r":.*", f": {left}", ln.rstrip("\r\n")) + eol
        out.append(ln)
        if not marked and "MEASUREMENT REPORT" in ln.upper():
            out.append(f"{COPY_MARK}: {os.path.basename(rep.path)}, {len(drop)} rows removed{eol}")
            marked = True
    tmp = dst + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.writelines(out)
    os.replace(tmp, dst)
    return dst
