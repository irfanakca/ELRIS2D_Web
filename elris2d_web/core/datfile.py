"""2B özdirenç .DAT veri dosyası okuyucu (yaygın metin biçimi).

Desteklenen dizilimler (3. satırdaki kod):
 1 Wenner, 2 pol-pol, 3 dipol-dipol, 4 Wenner-beta, 5 Wenner-gamma,
 6 pol-dipol, 7 Wenner-Schlumberger, 8 ekvatoryal dipol-dipol, 11 genel dizilim.
IP (yüklenebilirlik) ve ayrı liste halindeki topografya okunur.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import numpy as np
from ..i18n import tr

ARRAY_NAMES = {
    1: "Wenner", 2: "Pol-pol", 3: "Dipol-dipol", 4: "Wenner-beta",
    5: "Wenner-gamma", 6: "Pol-dipol", 7: "Wenner-Schlumberger",
    8: "Ekvatoryal dipol-dipol", 11: "Genel dizilim", 12: "Kuyu (genel)", 13: "Kuyu",
}

REMOTE = np.nan  # uzak (sonsuz) elektrot işareti


@dataclass
class Survey:
    title: str
    unit: float
    array: int
    # Her ölçüm için A, B, M, N x-koordinatları ve z (yükseklik/derinlik; yüzeyde 0).
    # Uzak elektrot NaN.
    ax: np.ndarray
    bx: np.ndarray
    mx: np.ndarray
    nx: np.ndarray
    az: np.ndarray
    bz: np.ndarray
    mz: np.ndarray
    nz: np.ndarray
    rho: np.ndarray                 # görünür özdirenç (Ohm.m)
    ip: np.ndarray | None = None    # yüklenebilirlik (varsa)
    ip_unit: str = ""
    topo: np.ndarray | None = None  # (n,2) x, yükseklik
    is_resistance: bool = False
    source: str = ""
    warnings: list = field(default_factory=list)
    # dosyadaki yerler (0 tabanlı satır): veri sayısı satırı ve her ölçünün satırı; write_subset kullanır
    count_line: int = -1
    data_lines: list = field(default_factory=list)
    err: np.ndarray | None = None   # ölçü hatası, % (CERES raporundan); verilirse ters çözüm ağırlıklı yapılır

    @property
    def n(self) -> int:
        return len(self.rho)

    @property
    def array_name(self) -> str:
        return tr(ARRAY_NAMES[self.array]) if self.array in ARRAY_NAMES else tr("Tip {}", self.array)

    def electrodes(self) -> np.ndarray:
        """Tekil elektrot konumları (x, z), uzak elektrotlar hariç."""
        xs = np.concatenate([self.ax, self.bx, self.mx, self.nx])
        zs = np.concatenate([self.az, self.bz, self.mz, self.nz])
        ok = ~np.isnan(xs)
        pts = np.round(np.column_stack([xs[ok], zs[ok]]), 6)
        pts = np.unique(pts, axis=0)
        return pts[np.lexsort((pts[:, 1], pts[:, 0]))]

    def midpoints(self) -> np.ndarray:
        xs = np.column_stack([self.ax, self.bx, self.mx, self.nx])
        return 0.5 * (np.nanmin(xs, axis=1) + np.nanmax(xs, axis=1))


def _tokens(line: str) -> list[str]:
    return [t for t in re.split(r"[,\s]+", line.strip()) if t]


def _is_number(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


def _standard_geometry(arr: int, x: float, a: float, n: float, xtype: int):
    """Standart dizilim satırından (A,B,M,N) x konumlarını üretir.

    xtype 0: x en soldaki elektrot, 1: x dizilim merkezi.
    """
    nan = REMOTE
    if arr == 1:  # Wenner alpha: A M N B
        e = [0, 3 * a, a, 2 * a]
    elif arr == 2:  # pol-pol: A M
        e = [0, nan, a, nan]
    elif arr in (3, 4):  # dipol-dipol: B A ... M N  (Wenner-beta: n=1)
        if arr == 4:
            n = 1
        # B=0, A=a, M=a+n*a, N=M+a
        e = [a, 0, a + n * a, 2 * a + n * a]
    elif arr == 5:  # Wenner-gamma: A M B N
        e = [0, 2 * a, a, 3 * a]
    elif arr == 6:  # pol-dipol
        if n >= 0:  # A ... M N
            e = [0, nan, n * a, n * a + a]
        else:       # N M ... A
            n = -n
            e = [a + n * a, nan, a, 0]
    elif arr == 7:  # Wenner-Schlumberger: A (na) M (a) N (na) B
        e = [0, 2 * n * a + a, n * a, n * a + a]
    else:
        raise ValueError(tr("Desteklenmeyen dizilim tipi: {}", arr))
    e = np.array(e, dtype=float)
    if xtype == 1:
        span = np.nanmax(e) - np.nanmin(e)
        e = e - span / 2.0
    return e + x


def read_dat(path: str) -> Survey:
    with open(path, "r", encoding="latin-1", errors="replace") as fh:
        lines = [ln.rstrip("\n\r") for ln in fh]
    # boş satırları atla ama sırayı koru
    it = iter([ln for ln in lines])
    pos = 0

    def nxt() -> str:
        nonlocal pos
        while pos < len(lines):
            s = lines[pos]
            pos += 1
            if s.strip():
                return s
        raise ValueError(tr("Beklenmeyen dosya sonu"))

    title = nxt().strip().strip('"').replace('"\t"', " ").replace('"', "")
    unit = float(_tokens(nxt())[0])
    arr = int(float(_tokens(nxt())[0]))
    warnings: list[str] = []
    is_res = False
    if arr in (12, 13):
        raise ValueError(tr("Kuyu (borehole) verileri henüz desteklenmiyor."))
    if arr == 8:
        raise ValueError(tr("Ekvatoryal dipol-dipol (3B geometri) henüz desteklenmiyor."))
    # "Remote electrodes included" bloğu (pol-pol / pol-dipol uzak elektrot konumları)
    if pos < len(lines) and "remote" in lines[pos].lower():
        nxt()
        while True:
            s = nxt()
            if "geometric" in s.lower():
                exact = "exact" in s.lower()
                break
        warnings.append(tr("Uzak elektrot(lar) sonsuzda kabul edildi (dosyada tam geometrik faktör kullanılmış; "
                           "uzak elektrot yakınsa küçük sapma olabilir).") if exact
                        else tr("Uzak elektrot(lar) sonsuzda kabul edildi."))
    if arr == 11:
        _sub = nxt()  # alt tip
        s = nxt()
        if not _is_number(_tokens(s)[0]):  # "Type of measurement ..."
            s = nxt()
        is_res = int(float(_tokens(s)[0])) == 1
        ndata = int(float(_tokens(nxt())[0]))
    else:
        ndata = int(float(_tokens(nxt())[0]))
    count_line = pos - 1
    xtype = int(float(_tokens(nxt())[0]))
    has_ip = int(float(_tokens(nxt())[0])) == 1
    ip_unit = ""
    if has_ip:
        nxt()                    # "Chargeability"
        ip_unit = nxt().strip()  # "msec"
        nxt()                    # gecikme, entegrasyon süresi

    A = np.full((ndata, 4), np.nan)
    Z = np.zeros((ndata, 4))
    rho = np.zeros(ndata)
    ipv = np.zeros(ndata) if has_ip else None
    data_lines = []
    for i in range(ndata):
        t = [float(v) for v in _tokens(nxt())]
        data_lines.append(pos - 1)
        if arr == 11:
            ne = int(t[0])
            coords = t[1:1 + 2 * ne]
            vals = t[1 + 2 * ne:]
            xs = coords[0::2]
            zs = coords[1::2]
            # genel dizilim sırası: C1 C2 P1 P2; 3/2 elektrotluda eksikler uzak
            if ne == 4:
                order = [0, 1, 2, 3]
            elif ne == 3:  # C1 P1 P2
                order = [0, None, 1, 2]
            elif ne == 2:  # C1 P1
                order = [0, None, 1, None]
            else:
                raise ValueError(tr("Satır {}: elektrot sayısı {}", i + 1, ne))
            for j, o in enumerate(order):
                if o is not None:
                    A[i, j] = xs[o]
                    Z[i, j] = zs[o]
        else:
            if arr in (1, 2, 4, 5):
                x, a = t[0], t[1]
                n = 1.0
                vals = t[2:]
            else:
                x, a, n = t[0], t[1], t[2]
                vals = t[3:]
            A[i] = _standard_geometry(arr, x, a, n, xtype)
        rho[i] = vals[0]
        if has_ip:
            ipv[i] = vals[1] if len(vals) > 1 else 0.0

    # --- topografya bölümü (varsa)
    topo = None
    rest = [ln.strip() for ln in lines[pos:] if ln.strip()]
    k = 0
    if k < len(rest) and not _is_number(_tokens(rest[k])[0]):
        k += 1  # "Topography in separate list"
    try:
        if k < len(rest):
            flag = int(float(_tokens(rest[k])[0]))
            if flag > 0 and k + 1 < len(rest):
                npt = int(float(_tokens(rest[k + 1])[0]))
                pts = []
                for ln in rest[k + 2:k + 2 + npt]:
                    tt = _tokens(ln)
                    pts.append((float(tt[0]), float(tt[1])))
                if pts:
                    topo = np.array(pts)
                    if flag != 2:
                        warnings.append(tr("Topografya tipi 1 (eğim boyunca mesafe) yaklaşık olarak işlendi."))
    except (ValueError, IndexError):
        topo = None  # topografya bölümü yok ya da farklı içerik

    if is_res:
        warnings.append(tr("Veriler direnç (Ohm) olarak verilmiş; geometrik faktörle görünür özdirence çevrilecek."))

    # Yuvarlama kaynaklı neredeyse çakışık elektrotları birleştir (tol = 0.01 a)
    A = _snap(A, 0.01 * unit)

    s = Survey(title=title, unit=unit, array=arr,
               ax=A[:, 0], bx=A[:, 1], mx=A[:, 2], nx=A[:, 3],
               az=Z[:, 0], bz=Z[:, 1], mz=Z[:, 2], nz=Z[:, 3],
               rho=rho, ip=ipv, ip_unit=ip_unit, topo=topo,
               is_resistance=is_res, source=path, warnings=warnings,
               count_line=count_line, data_lines=data_lines)
    # Genel dizilimde z yüzeyde 0 kabul; topografya varsa yükseklik ayrıca uygulanır.
    if is_res:
        k_geo = geometric_factor(s)
        s.rho = s.rho * k_geo
    return s


def write_subset(src: str, dst: str, removed) -> int:
    """``src`` dosyasının ``removed`` (0 tabanlı ölçü sıraları) dışında kalan verilerle kopyasını yazar.

    Yalnız çıkarılan ölçü satırları silinir ve veri sayısı düzeltilir; başlık, IP, topografya, sayı
    biçimi ve satır sonları aynen kalır. Kalan veri sayısını döndürür."""
    s = read_dat(src)
    removed = {int(i) for i in removed}
    if any(not 0 <= i < s.n for i in removed):
        raise ValueError(tr("çıkarılan veriler dosyayla uyuşmuyor"))
    left = s.n - len(removed)
    if left < 1:
        raise ValueError(tr("bütün veriler çıkarılmış"))
    if os.path.exists(dst) and os.path.samefile(src, dst):
        raise ValueError(tr("özgün veri dosyasının üzerine yazılmaz; başka bir ad seçin"))
    with open(src, "r", encoding="latin-1", newline="") as fh:      # newline="": satır sonları korunur
        lines = list(fh)
    lines[s.count_line] = re.sub(r"[^,\s]+", str(left), lines[s.count_line], count=1)
    drop = {s.data_lines[i] for i in removed}
    tmp = dst + ".tmp"
    with open(tmp, "w", encoding="latin-1", newline="") as fh:
        fh.writelines(ln for k, ln in enumerate(lines) if k not in drop)
    os.replace(tmp, dst)
    return left


def _snap(A: np.ndarray, tol: float) -> np.ndarray:
    vals = A[~np.isnan(A)]
    if vals.size == 0:
        return A
    u = np.unique(vals)
    groups = np.concatenate([[0], np.cumsum(np.diff(u) > tol)])
    # her grubun temsilcisi: grubun ortalaması, 6 ondalığa yuvarlı
    rep = np.round(np.bincount(groups, weights=u) / np.bincount(groups), 6)
    out = A.copy()
    ok = ~np.isnan(A)
    out[ok] = rep[groups[np.searchsorted(u, A[ok])]]
    return out


def _pair_inv_dist(x1, z1, x2, z2):
    r = np.hypot(x1 - x2, z1 - z2)
    with np.errstate(divide="ignore", invalid="ignore"):
        v = np.where(np.isnan(r), 0.0, 1.0 / r)
    return v


def geometric_factor(s: Survey) -> np.ndarray:
    """Yatay yüzey üzerindeki yarı-uzay geometrik faktörü (yüzey elektrotları)."""
    g = (_pair_inv_dist(s.ax, 0, s.mx, 0) - _pair_inv_dist(s.ax, 0, s.nx, 0)
         - _pair_inv_dist(s.bx, 0, s.mx, 0) + _pair_inv_dist(s.bx, 0, s.nx, 0))
    with np.errstate(divide="ignore"):
        return 2.0 * np.pi / g


def median_depth(s: Survey) -> np.ndarray:
    """Her ölçüm için ortanca araştırma derinliği (Edwards 1977 tanımı).

    Homojen yarı-uzayın 1B duyarlılığından genel olarak hesaplanır:
    kümülatif duyarlılık 1 - sum(s_ij/sqrt(r^2+4z^2)) / sum(s_ij/r) = 0.5.
    """
    pairs = [(s.ax, s.mx, 1.0), (s.ax, s.nx, -1.0), (s.bx, s.mx, -1.0), (s.bx, s.nx, 1.0)]
    rs, sg = [], []
    for e1, e2, sign in pairs:
        r = np.abs(e1 - e2)
        rs.append(r)
        sg.append(np.where(np.isnan(r), 0.0, sign))
    rs = np.nan_to_num(np.array(rs), nan=1.0)
    sg = np.array(sg)
    g0 = np.sum(sg / rs, axis=0)
    lo = np.zeros(s.n)
    hi = np.full(s.n, 10.0) * np.max(rs, axis=0)
    for _ in range(60):
        z = 0.5 * (lo + hi)
        c = 1.0 - np.sum(sg / np.sqrt(rs ** 2 + 4 * z ** 2), axis=0) / g0
        lo = np.where(c < 0.5, z, lo)
        hi = np.where(c >= 0.5, z, hi)
    return 0.5 * (lo + hi)
