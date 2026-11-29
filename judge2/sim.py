"""Быстрый симулятор judge2: вектор состояния с пакетом входов (столбцы), без Qiskit Operator.

Состояние хранится как массив формы (2^n, B): B входов считаются одним проходом по схеме.
Тензорный вид: reshape([2]*n + [B]); ось кубита q — n-1-q.
Быстрые пути: диагональные гейты (умножение), перестановки (индексация), управляемые гейты
(работа только с подмассивом, где управляющие кубиты в нужном состоянии).
"""
from __future__ import annotations

import math

import numpy as np

from . import fuse, kern
from .ir import Program, Unsupported, lower, phase_factor

USE_KERNELS = kern.HAVE_NUMBA

_PERM_CACHE: dict = {}


def _apply_1q(T, axis, m):
    sel0 = (slice(None),) * axis + (0,)
    sel1 = (slice(None),) * axis + (1,)
    a0, a1 = T[sel0], T[sel1]
    m00, m01, m10, m11 = m[0, 0], m[0, 1], m[1, 0], m[1, 1]
    if m01 == 0 and m10 == 0:
        if m00 != 1:
            a0 *= m00
        if m11 != 1:
            a1 *= m11
        return
    if m00 == 0 and m11 == 0:
        t = a0.copy()
        if m01 == 1:
            a0[...] = a1
        else:
            np.multiply(a1, m01, out=a0)
        if m10 == 1:
            a1[...] = t
        else:
            np.multiply(t, m10, out=a1)
        return
    n0 = m00 * a0 + m01 * a1
    a1 *= m11
    a1 += m10 * a0
    a0[...] = n0


def _apply_kq(T, axes, M):
    k = len(axes)
    Mt = M.reshape([2] * (2 * k))
    res = np.tensordot(Mt, T, axes=(list(range(k, 2 * k)), axes))
    T[...] = np.moveaxis(res, list(range(k)), axes)


def _axes(qubits, n):
    # бит a индекса матрицы — кубит qubits[a]; в тензоре старший бит идёт первым
    k = len(qubits)
    return [n - 1 - qubits[k - 1 - a] for a in range(k)]


def _diag_bcast(diag, qubits, ndim, axmap):
    """Диагональ на кубитах qubits -> массив для broadcast по тензору с ndim осями."""
    k = len(qubits)
    d = np.asarray(diag).reshape([2] * k)  # оси: qubits[k-1], ..., qubits[0]
    src_axes = [axmap[qubits[k - 1 - a]] for a in range(k)]
    order = np.argsort(src_axes)
    d = np.transpose(d, order)
    shape = [1] * ndim
    for ax in sorted(src_axes):
        shape[ax] = 2
    return d.reshape(shape)


def _apply_perm(T, qubits, perm, phase, axmap, ndim):
    k = len(qubits)
    axes = [axmap[qubits[k - 1 - a]] for a in range(k)]
    if k == 1:
        if perm[0] == 1:  # X с фазами
            _apply_1q(T, axes[0], np.array([[0, phase[1]], [phase[0], 0]]))
        else:
            _apply_1q(T, axes[0], np.diag(phase))
        return
    # переставляем оси подрегистра вперёд, работаем с плоским индексом подрегистра
    V = np.moveaxis(T, axes, list(range(k)))
    shp = V.shape
    flat = V.reshape((1 << k, -1))
    out = np.empty_like(flat)
    out[perm] = flat * phase[:, None]
    T[...] = np.moveaxis(out.reshape(shp), list(range(k)), axes)


def _apply(T, o, n, axmap):
    kind = o[0]
    if kind == "u":
        qs = o[1]
        if len(qs) == 1:
            _apply_1q(T, axmap[qs[0]], o[2])
        else:
            _apply_kq(T, [axmap[qs[len(qs) - 1 - a]] for a in range(len(qs))], o[2])
    elif kind == "d":
        qs = o[1]
        if len(qs) == 1:
            ax = axmap[qs[0]]
            d = o[2]
            if d[0] != 1:
                T[(slice(None),) * ax + (0,)] *= d[0]
            if d[1] != 1:
                T[(slice(None),) * ax + (1,)] *= d[1]
        else:
            T *= _diag_bcast(o[2], qs, T.ndim, axmap)
    elif kind == "p":
        _apply_perm(T, o[1], o[2], o[3], axmap, T.ndim)
    elif kind == "c":
        ctrls, state, inner = o[1], o[2], o[3]
        idx = [slice(None)] * T.ndim
        for i, c in enumerate(ctrls):
            idx[axmap[c]] = (state >> i) & 1
        V = T[tuple(idx)]
        removed = sorted(axmap[c] for c in ctrls)
        sub = {}
        for q, ax in axmap.items():
            if q in ctrls:
                continue
            sub[q] = ax - sum(1 for r in removed if r < ax)
        _apply(V, inner, n, sub)
    else:
        raise Unsupported(kind)


def _exec(plan, psi, n):
    T = None
    for st in plan:
        fn = st[0]
        if fn == "np":
            o, ctrls, cstate = st[1], st[2], st[3]
            if T is None:
                T = psi.reshape([2] * n + [psi.shape[1]])
            _apply(T, ("c", ctrls, cstate, o) if ctrls else o, n, {q: n - 1 - q for q in range(n)})
        else:
            fn(psi, *st[1])


def run_unitary(prog: Program, psi: np.ndarray) -> np.ndarray:
    """psi: (2^n, B) — применить к столбцам унитарную часть схемы (без измерений). На месте."""
    if not USE_KERNELS:
        return run_unitary_np(prog, psi)
    if prog.plan is None:
        if any(o[0] in ("r", "if") for o in prog.ops):
            raise Unsupported("динамическая схема: нужен run_branches")
        prog.plan = fuse.make_plan([o for o in prog.ops if o[0] != "m"])
    _exec(prog.plan, psi, prog.n)
    if prog.phase:
        psi *= phase_factor(prog)
    return psi


def run_unitary_np(prog: Program, psi: np.ndarray) -> np.ndarray:
    """То же на чистом numpy (без numba и без слияния гейтов) — для сравнения и как запасной путь."""
    n = prog.n
    B = psi.shape[1]
    T = psi.reshape([2] * n + [B])
    axmap = {q: n - 1 - q for q in range(n)}
    for o in prog.ops:
        if o[0] == "m":
            continue
        if o[0] in ("r", "if"):
            raise Unsupported("динамическая схема: нужен run_branches")
        _apply(T, o, n, axmap)
    if prog.phase:
        psi *= phase_factor(prog)
    return psi


def basis_columns(n, cols, d_in=None):
    """Матрица (2^n, len(cols)) из базисных векторов |x> для x из cols (вспомогательные в |0>)."""
    cols = np.asarray(cols, dtype=np.int64)
    psi = np.zeros((1 << n, cols.size), dtype=complex)
    psi[cols, np.arange(cols.size)] = 1
    return psi


def apply_to_inputs(qc_or_prog, inputs, n=None):
    """Применить схему к набору входов: inputs (2^d, K), вход на младших кубитах."""
    prog = qc_or_prog if isinstance(qc_or_prog, Program) else lower(qc_or_prog)
    N = prog.n
    inputs = np.asarray(inputs, dtype=complex)
    if inputs.ndim == 1:
        inputs = inputs[:, None]
    psi = np.zeros((1 << N, inputs.shape[1]), dtype=complex)
    psi[: inputs.shape[0]] = inputs
    return run_unitary(prog, psi)


def unitary(qc_or_prog, ncols=None):
    prog = qc_or_prog if isinstance(qc_or_prog, Program) else lower(qc_or_prog)
    N = prog.n
    ncols = (1 << N) if ncols is None else ncols
    return run_unitary(prog, basis_columns(N, range(ncols)))


# ---------------------------------------------------------------- динамические схемы


def run_branches(prog: Program, psi0=None, tol=1e-12):
    """Ветви схемы с измерениями, reset и if_else. Все ветви — столбцы одного массива.

    Возвращает (psi (2^n, B) с ненормированными столбцами, cl (B, ncl) int8).
    Вес ветви — квадрат нормы её столбца.
    """
    n = prog.n
    if psi0 is None:
        psi = np.zeros((1 << n, 1), dtype=complex)
        psi[0, 0] = 1
    else:
        psi = np.asarray(psi0, dtype=complex).reshape(-1, 1).copy()
    cl = np.zeros((1, max(prog.ncl, 1)), dtype=np.int8)
    psi, cl = _run_dyn(prog.ops, psi, cl, n, tol)
    if prog.phase:
        psi *= phase_factor(prog)
    return psi, cl[:, : prog.ncl]


def _split(psi, cl, q, n, tol):
    """Измерение кубита q во всех ветвях: каждая ветвь делится на две (b=0, b=1)."""
    B = psi.shape[1]
    T = psi.reshape(1 << (n - 1 - q), 2, -1, B)
    p0 = np.zeros_like(T)
    p0[:, 0] = T[:, 0]
    p1 = np.zeros_like(T)
    p1[:, 1] = T[:, 1]
    p0 = p0.reshape(-1, B)
    p1 = p1.reshape(-1, B)
    w0 = np.einsum("ij,ij->j", p0.conj(), p0).real
    w1 = np.einsum("ij,ij->j", p1.conj(), p1).real
    keep0, keep1 = w0 > tol, w1 > tol
    return p0[:, keep0], p1[:, keep1], keep0, keep1


def _run_dyn(ops, psi, cl, n, tol):
    axmap = {q: n - 1 - q for q in range(n)}
    for o in ops:
        kind = o[0]
        if kind == "m":
            q, c = o[1], o[2]
            a, b, k0, k1 = _split(psi, cl, q, n, tol)
            c0, c1 = cl[k0].copy(), cl[k1].copy()
            c0[:, c] = 0
            c1[:, c] = 1
            psi = np.concatenate([a, b], axis=1)
            cl = np.concatenate([c0, c1], axis=0)
        elif kind == "r":
            q = o[1]
            a, b, k0, k1 = _split(psi, cl, q, n, tol)
            if b.shape[1]:
                Tb = b.reshape([2] * n + [b.shape[1]])
                _apply_1q(Tb, axmap[q], np.array([[0, 1], [1, 0]], dtype=complex))
            psi = np.concatenate([a, b], axis=1)
            cl = np.concatenate([cl[k0], cl[k1]], axis=0)
        elif kind == "if":
            bits, value, then_ops, else_ops = o[1], o[2], o[3], o[4]
            got = np.zeros(cl.shape[0], dtype=np.int64)
            for i, c in enumerate(bits):
                got |= cl[:, c].astype(np.int64) << i
            mask = got == value
            parts_psi, parts_cl = [], []
            for sel, block in ((mask, then_ops), (~mask, else_ops)):
                if not sel.any():
                    continue
                p, c = psi[:, sel].copy(), cl[sel].copy()
                if block:
                    p, c = _run_dyn(block, p, c, n, tol)
                parts_psi.append(p)
                parts_cl.append(c)
            psi = np.concatenate(parts_psi, axis=1)
            cl = np.concatenate(parts_cl, axis=0)
        else:
            if USE_KERNELS:
                _exec([fuse.step(o)], psi, n)
            else:
                T = psi.reshape([2] * n + [psi.shape[1]])
                _apply(T, o, n, axmap)
    return psi, cl


def distribution(qc_or_prog, psi0=None):
    """{'c_{C-1}...c_0': p} — распределение классических битов в конце схемы."""
    prog = qc_or_prog if isinstance(qc_or_prog, Program) else lower(qc_or_prog)
    C = prog.ncl
    if not prog.dynamic:
        return {"0" * C: 1.0} if C else {"": 1.0}
    if prog.terminal:
        n = prog.n
        if psi0 is None:
            psi = np.zeros((1 << n, 1), dtype=complex)
            psi[0, 0] = 1
        else:
            psi = np.asarray(psi0, dtype=complex).reshape(-1, 1).copy()
        run_unitary(prog, psi)
        probs = (psi[:, 0].real ** 2 + psi[:, 0].imag ** 2)
        idx = np.arange(1 << n, dtype=np.int64)
        key = np.zeros(1 << n, dtype=np.int64)
        last = {}
        for o in prog.ops:
            if o[0] == "m":
                last[o[2]] = o[1]
        for c, q in last.items():
            key |= ((idx >> q) & 1) << c
        acc = np.bincount(key, weights=probs, minlength=1 << C) if C <= 24 else None
        if acc is None:
            raise Unsupported("слишком много классических битов")
        nz = np.nonzero(acc > 1e-15)[0]
        return {format(int(k), f"0{C}b"): float(acc[k]) for k in nz}
    psi, cl = run_branches(prog, psi0)
    w = np.einsum("ij,ij->j", psi.conj(), psi).real
    out = {}
    for j in range(psi.shape[1]):
        key = "".join(str(int(b)) for b in reversed(cl[j]))
        out[key] = out.get(key, 0.0) + float(w[j])
    return out


__all__ = ["run_unitary", "apply_to_inputs", "unitary", "run_branches", "distribution", "basis_columns", "math"]
