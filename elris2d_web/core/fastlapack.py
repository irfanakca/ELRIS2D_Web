"""Bantlı Cholesky (LAPACK dpbtrf/dpbtrs) için GIL'siz, çok çekirdekli sarmalayıcı.

scipy'nin içinde gelen OpenBLAS kütüphanesi ctypes ile doğrudan çağrılır;
ctypes yabancı fonksiyon çağrısı sırasında GIL'i bırakır, böylece çoklu sağ
taraf sütun gruplarına bölünüp iş parçacıklarında gerçekten paralel çözülür.
Kütüphane bulunamazsa scipy sarmalayıcılarına geri düşülür.
"""
from __future__ import annotations

import ctypes
import glob
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy.linalg.lapack import dpbtrf as _sp_dpbtrf, dpbtrs as _sp_dpbtrs
from ..i18n import tr

NTHREADS = max(1, min(24, os.cpu_count() or 2))
_pool = ThreadPoolExecutor(NTHREADS)

_lib = None
_set_threads = None   # kütüphanenin iç iş parçacığı sayısını ayarlayan fonksiyon


def _candidates():
    import sys
    import scipy
    sp = os.path.dirname(scipy.__file__)
    site = os.path.dirname(sp)
    c = []
    # pip tekerlekleri: scipy kendi OpenBLAS'ını taşır
    c += glob.glob(os.path.join(site, "scipy.libs", "*openblas*.dll"))
    c += glob.glob(os.path.join(site, "scipy.libs", "*openblas*.so*"))
    c += glob.glob(os.path.join(sp, ".dylibs", "*openblas*"))
    # conda: ortamın ortak BLAS/LAPACK kütüphaneleri
    pre = sys.prefix
    for pat in (r"Library\bin\*openblas*.dll", r"Library\bin\liblapack.dll", r"Library\bin\mkl_rt*.dll",
                "lib/libopenblas*.so*", "lib/liblapack.so*", "lib/libmkl_rt.so*",
                "lib/libopenblas*.dylib", "lib/liblapack*.dylib"):
        c += glob.glob(os.path.join(pre, *pat.replace("\\", "/").split("/")))
    return c


try:
    for _p in _candidates():
        try:
            _l = ctypes.CDLL(_p)
            for pre in ("scipy_", ""):
                if hasattr(_l, pre + "dpbtrs_") and hasattr(_l, pre + "dpbtrf_"):
                    _lib = (_l, pre)
                    break
        except OSError:
            continue
        if _lib:
            break
except Exception:
    _lib = None

if _lib:
    _l, _pre = _lib
    _trf = getattr(_l, _pre + "dpbtrf_")
    _trs = getattr(_l, _pre + "dpbtrs_")
    _P = ctypes.POINTER(ctypes.c_int)
    _D = ctypes.POINTER(ctypes.c_double)
    _trf.argtypes = [ctypes.c_char_p, _P, _P, _D, _P, _P, ctypes.c_size_t]
    _trs.argtypes = [ctypes.c_char_p, _P, _P, _P, _D, _P, _D, _P, _P, ctypes.c_size_t]
    _trf.restype = None
    _trs.restype = None
    # BLAS'ın kendi iç iş parçacıklarını kapat (biz dışarıdan paralel çalıştırıyoruz)
    for _name in (_pre + "openblas_set_num_threads", "openblas_set_num_threads",
                  "MKL_Set_Num_Threads", "mkl_set_num_threads"):
        if hasattr(_l, _name):
            _f = getattr(_l, _name)
            _f.argtypes = [ctypes.c_int]
            _set_threads = _f
            break
    if _set_threads is not None:
        _set_threads(1)



def _selftest() -> bool:
    """Küçük bir bantlı sistemi scipy ile karşılaştır; tutmazsa ctypes yolu kapatılır."""
    try:
        n, kd = 12, 2
        A = np.diag(np.full(n, 4.0)) + np.diag(np.full(n - 1, -1.0), 1) + np.diag(np.full(n - 1, -1.0), -1) \
            + np.diag(np.full(n - 2, -0.5), 2) + np.diag(np.full(n - 2, -0.5), -2)
        ab = np.zeros((kd + 1, n), order="F")
        for k in range(kd + 1):
            ab[k, :n - k] = np.diag(A, -k)
        B = np.asfortranarray(np.arange(1.0, 2 * n + 1).reshape(n, 2))
        X = pbtrs_lower(pbtrf_lower(ab), B.copy(), nthreads=2)
        return bool(np.allclose(A @ X, B, rtol=1e-10, atol=1e-10))
    except Exception:
        return False


class blas_threads:
    """Yoğun (dense) LAPACK adımları için scipy OpenBLAS'ın çok çekirdekli
    çalışmasını geçici olarak açar; bantlı çözümler tek iş parçacıklı kalır."""

    def __init__(self, n: int | None = None):
        self.n = n or NTHREADS

    def __enter__(self):
        if _set_threads is not None:
            _set_threads(self.n)
        return self

    def __exit__(self, *a):
        if _set_threads is not None:
            _set_threads(1)
        return False


def _ip(v):
    return ctypes.byref(ctypes.c_int(v))


def pbtrf_lower(ab: np.ndarray) -> np.ndarray:
    """ab: (kd+1, n) F-sıralı, alt bant formu. Yerinde çarpanlara ayırır."""
    if not _lib:
        c, info = _sp_dpbtrf(ab, lower=1, overwrite_ab=1)
        if info != 0:
            raise np.linalg.LinAlgError(tr("Cholesky başarısız (info={})", info))
        return c
    ab = np.asfortranarray(ab)
    kd1, n = ab.shape
    info = ctypes.c_int(0)
    _trf(b"L", _ip(n), _ip(kd1 - 1), ab.ctypes.data_as(_D), _ip(kd1), ctypes.byref(info), 1)
    if info.value != 0:
        raise np.linalg.LinAlgError(tr("Cholesky başarısız (info={}); model değerlerini kontrol edin.", info.value))
    return ab


def pbtrs_lower(cb: np.ndarray, B: np.ndarray, nthreads: int | None = None) -> np.ndarray:
    """L L^T X = B, B (n, nrhs) F-sıralı; yerinde, sütun grupları paralel."""
    if not _lib:
        X, info = _sp_dpbtrs(cb, B, lower=1, overwrite_b=1)
        return X
    B = np.asfortranarray(B)
    kd1, n = cb.shape
    nrhs = B.shape[1]
    nth = min(nthreads or NTHREADS, nrhs)
    edges = [int(v) for v in np.linspace(0, nrhs, nth + 1)]
    abp = cb.ctypes.data_as(_D)
    base = B.ctypes.data

    def work(i):
        c0, c1 = edges[i], edges[i + 1]
        if c1 <= c0:
            return 0
        info = ctypes.c_int(0)
        ptr = ctypes.cast(base + c0 * n * 8, _D)
        _trs(b"L", _ip(n), _ip(kd1 - 1), _ip(c1 - c0), abp, _ip(kd1), ptr, _ip(n), ctypes.byref(info), 1)
        return info.value

    infos = list(_pool.map(work, range(nth)))
    if any(infos):
        raise np.linalg.LinAlgError(tr("Bantlı çözüm başarısız"))
    return B


if _lib and not _selftest():
    _lib = None
    _set_threads = None
BACKEND = "lapack-ctypes" if _lib else "scipy"
