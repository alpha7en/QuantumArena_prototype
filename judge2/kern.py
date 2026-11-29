"""Ядра numba для judge2.sim: применение гейтов на месте, без временных массивов.

psi — массив (2^n, B) complex128 в C-порядке; кубит q — бит q номера строки.
Если numba нет, judge2.sim работает на numpy (медленнее на больших n, вердикты те же).
"""
from __future__ import annotations

import numpy as np

try:
    from numba import njit
    HAVE_NUMBA = True
except Exception:  # pragma: no cover
    HAVE_NUMBA = False

    def njit(*a, **k):
        def deco(f):
            return f
        return deco if not (a and callable(a[0])) else a[0]


@njit(cache=True)
def _insert_zeros(i, pos):
    for p in pos:
        i = ((i >> p) << (p + 1)) | (i & ((1 << p) - 1))
    return i


@njit(cache=True)
def apply_1q(psi, q, m00, m01, m10, m11, pos, cv):
    """2x2 на кубите q там, где биты управляющих = cv; pos — отсортированные позиции (q и управляющие)."""
    D, B = psi.shape
    nb = pos.size
    step = 1 << q
    for i in range(D >> nb):
        i0 = _insert_zeros(i, pos) | cv
        i1 = i0 | step
        for b in range(B):
            a0 = psi[i0, b]
            a1 = psi[i1, b]
            psi[i0, b] = m00 * a0 + m01 * a1
            psi[i1, b] = m10 * a0 + m11 * a1


@njit(cache=True)
def apply_diag1(psi, q, d0, d1, pos, cv):
    D, B = psi.shape
    nb = pos.size
    step = 1 << q
    for i in range(D >> nb):
        i0 = _insert_zeros(i, pos) | cv
        i1 = i0 | step
        for b in range(B):
            psi[i0, b] *= d0
            psi[i1, b] *= d1


@njit(cache=True)
def apply_x(psi, q, pos, cv):
    D, B = psi.shape
    nb = pos.size
    step = 1 << q
    for i in range(D >> nb):
        i0 = _insert_zeros(i, pos) | cv
        i1 = i0 | step
        for b in range(B):
            t = psi[i0, b]
            psi[i0, b] = psi[i1, b]
            psi[i1, b] = t


@njit(cache=True)
def apply_phase_mask(psi, ph, pos, cv):
    """Умножить на ph амплитуды, где биты на позициях pos равны cv (CZ, CCZ, MCP, CP...)."""
    D, B = psi.shape
    nb = pos.size
    for i in range(D >> nb):
        j = _insert_zeros(i, pos) | cv
        for b in range(B):
            psi[j, b] *= ph


@njit(cache=True)
def apply_kq(psi, offs, M, pos, cv):
    """Плотная матрица 2^k x 2^k: offs[j] — смещение базисного индекса j подрегистра."""
    D, B = psi.shape
    nb = pos.size
    K = offs.size
    tmp = np.empty(K, dtype=np.complex128)
    for i in range(D >> nb):
        base = _insert_zeros(i, pos) | cv
        for b in range(B):
            for j in range(K):
                tmp[j] = psi[base + offs[j], b]
            for r in range(K):
                s = 0j
                for j in range(K):
                    s += M[r, j] * tmp[j]
                psi[base + offs[r], b] = s


@njit(cache=True)
def apply_diagk(psi, qs, diag, pos, cv):
    """Диагональ на кубитах qs (бит a индекса диагонали — кубит qs[a]) там, где управляющие = cv."""
    D, B = psi.shape
    nb = pos.size
    k = qs.size
    for i in range(D >> nb):
        base = _insert_zeros(i, pos) | cv
        for j in range(1 << k):
            idx = base
            for a in range(k):
                if (j >> a) & 1:
                    idx |= 1 << qs[a]
            d = diag[j]
            for b in range(B):
                psi[idx, b] *= d


def warmup():
    """Компиляция ядер заранее (в пуле проверяющих — один раз при старте процесса)."""
    warmup2()
    psi = np.zeros((8, 2), dtype=np.complex128)
    psi[0] = 1
    pos = np.array([0], dtype=np.int64)
    apply_1q(psi, 0, 1 + 0j, 0j, 0j, 1 + 0j, pos, 0)
    apply_diag1(psi, 0, 1 + 0j, 1 + 0j, pos, 0)
    apply_x(psi, 0, pos, 0)
    apply_phase_mask(psi, 1 + 0j, pos, 0)
    apply_kq(psi, np.array([0, 1], dtype=np.int64), np.eye(2, dtype=np.complex128), pos, 0)
    apply_diagk(psi, np.array([0], dtype=np.int64), np.ones(2, dtype=np.complex128), pos, 0)


@njit(cache=True)
def u1_nc(psi, q, m00, m01, m10, m11):
    """2x2 на кубите q без управляющих: два вложенных цикла без вставки битов."""
    D, B = psi.shape
    step = 1 << q
    for hi in range(0, D, 2 * step):
        for lo in range(step):
            i0 = hi + lo
            i1 = i0 + step
            for b in range(B):
                a0 = psi[i0, b]
                a1 = psi[i1, b]
                psi[i0, b] = m00 * a0 + m01 * a1
                psi[i1, b] = m10 * a0 + m11 * a1


@njit(cache=True)
def u2_nc(psi, q0, q1, M):
    """4x4 на кубитах q0 < q1 без управляющих (бит 0 индекса матрицы — q0)."""
    D, B = psi.shape
    s0 = 1 << q0
    s1 = 1 << q1
    m00, m01, m02, m03 = M[0, 0], M[0, 1], M[0, 2], M[0, 3]
    m10, m11, m12, m13 = M[1, 0], M[1, 1], M[1, 2], M[1, 3]
    m20, m21, m22, m23 = M[2, 0], M[2, 1], M[2, 2], M[2, 3]
    m30, m31, m32, m33 = M[3, 0], M[3, 1], M[3, 2], M[3, 3]
    for a in range(0, D, 2 * s1):
        for c in range(0, s1, 2 * s0):
            for e in range(s0):
                i0 = a + c + e
                i1 = i0 + s0
                i2 = i0 + s1
                i3 = i2 + s0
                for b in range(B):
                    x0 = psi[i0, b]
                    x1 = psi[i1, b]
                    x2 = psi[i2, b]
                    x3 = psi[i3, b]
                    psi[i0, b] = m00 * x0 + m01 * x1 + m02 * x2 + m03 * x3
                    psi[i1, b] = m10 * x0 + m11 * x1 + m12 * x2 + m13 * x3
                    psi[i2, b] = m20 * x0 + m21 * x1 + m22 * x2 + m23 * x3
                    psi[i3, b] = m30 * x0 + m31 * x1 + m32 * x2 + m33 * x3


@njit(cache=True)
def x_c1(psi, c, t):
    """CX: обмен половин там, где управляющий кубит c = 1."""
    D, B = psi.shape
    sc = 1 << c
    st = 1 << t
    lo, hi = (c, t) if c < t else (t, c)
    slo, shi = 1 << lo, 1 << hi
    for a in range(0, D, 2 * shi):
        for m in range(0, shi, 2 * slo):
            for e in range(slo):
                i0 = a + m + e + sc
                i1 = i0 + st
                for b in range(B):
                    tmp = psi[i0, b]
                    psi[i0, b] = psi[i1, b]
                    psi[i1, b] = tmp


def warmup2():
    psi = np.zeros((8, 2), dtype=np.complex128)
    psi[0] = 1
    u1_nc(psi, 0, 1 + 0j, 0j, 0j, 1 + 0j)
    u2_nc(psi, 0, 1, np.eye(4, dtype=np.complex128))
    x_c1(psi, 0, 1)
