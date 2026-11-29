"""Слияние гейтов и план исполнения для ядер numba.

1. Однокубитные гейты копятся на проводе и вливаются в ближайший двухкубитный блок (до или после).
2. Подряд идущие двухкубитные блоки на одной паре кубитов перемножаются.
3. Каждая операция превращается в вызов ядра: X/CX/MCX — обмен, CZ/CCZ/CP — умножение по маске,
   остальное — плотная матрица на 1–3 кубитах; редкие широкие перестановки — запасной путь numpy.
"""
from __future__ import annotations

import numpy as np

from . import kern

I2 = np.eye(2, dtype=complex)


def _dense(o):
    """Плотная матрица операции на её кубитах (sorted), если кубитов не больше двух; иначе None."""
    kind = o[0]
    if kind == "u" or kind == "d" or kind == "p":
        qs = o[1]
        if len(qs) > 2:
            return None
        k = len(qs)
        if kind == "u":
            M = np.asarray(o[2], dtype=complex)
        elif kind == "d":
            M = np.diag(np.asarray(o[2], dtype=complex))
        else:
            M = np.zeros((1 << k, 1 << k), dtype=complex)
            M[o[2], np.arange(1 << k)] = o[3]
        return _sorted(qs, M)
    if kind == "c":
        ctrls, state, inner = o[1], o[2], o[3]
        if len(ctrls) + len(inner[1]) > 2 or inner[0] not in ("u", "d", "p"):
            return None
        iq, iM = _dense(inner)
        if len(ctrls) == 0:
            return iq, iM
        c = ctrls[0]
        t = iq[0]
        # матрица на (t, c): бит 0 — t, бит 1 — c
        M = np.eye(4, dtype=complex)
        cb = state & 1
        idx = [cb << 1 | 0, cb << 1 | 1]
        M[np.ix_(idx, idx)] = iM
        return _sorted((t, c), M)
    return None


def _sorted(qs, M):
    qs = tuple(qs)
    if len(qs) <= 1 or qs[0] < qs[1]:
        return qs, M
    # поменять порядок битов индекса: (a, b) -> (b, a)
    P = np.array([0, 2, 1, 3])
    return (qs[1], qs[0]), M[np.ix_(P, P)]


def fuse(ops):
    """Список операций -> список операций, где 1q-гейты слиты с соседями. Операции m/r/if не трогаем."""
    out = []
    last = {}  # кубит -> индекс в out последней операции на нём
    pend = {}  # кубит -> накопленная 2x2

    def block_on(j, qs):
        return j is not None and out[j] is not None and out[j][0] == "u" and tuple(out[j][1]) == qs

    def flush(q):
        P = pend.pop(q, None)
        if P is None:
            return
        j = last.get(q)
        if j is not None and out[j][0] == "u" and len(out[j][1]) == 2 and q in out[j][1]:
            a, b = out[j][1]
            K = np.kron(I2, P) if q == a else np.kron(P, I2)
            out[j] = ("u", (a, b), K @ out[j][2])
            return
        out.append(("u", (q,), P))
        last[q] = len(out) - 1

    for o in ops:
        kind = o[0]
        if kind in ("u", "d") and len(o[1]) == 1:
            q = o[1][0]
            M = o[2] if kind == "u" else np.diag(o[2])
            pend[q] = M @ pend[q] if q in pend else np.asarray(M, dtype=complex)
            continue
        if kind in ("m", "r", "if"):
            for q in list(pend):
                flush(q)
            out.append(o)
            last.clear()
            continue
        d = _dense(o)
        if d is not None and len(d[0]) == 2:
            qs, M = d
            a, b = qs
            Pa, Pb = pend.pop(a, None), pend.pop(b, None)
            if Pa is not None or Pb is not None:
                M = M @ np.kron(Pb if Pb is not None else I2, Pa if Pa is not None else I2)
            ja, jb = last.get(a), last.get(b)
            if ja is not None and ja == jb and block_on(ja, qs):
                out[ja] = ("u", qs, M @ out[ja][2])
                continue
            if Pa is None and Pb is None:
                out.append(o)  # без слияния: оставляем дешёвое ядро (CX, CZ, ...)
            else:
                out.append(("u", qs, M))
            last[a] = last[b] = len(out) - 1
            continue
        for q in _qubits(o):
            flush(q)
        out.append(o)
        for q in _qubits(o):
            last[q] = len(out) - 1
    for q in list(pend):
        flush(q)
    return out


def _qubits(o):
    if o[0] in ("u", "d", "p"):
        return tuple(o[1])
    if o[0] == "c":
        return tuple(o[1]) + _qubits(o[3])
    return ()


# ---------------------------------------------------------------- план для ядер

def _offs(qs):
    k = len(qs)
    return np.array([sum(((j >> a) & 1) << qs[a] for a in range(k)) for j in range(1 << k)], dtype=np.int64)


def step(o, ctrls=(), cstate=0):
    """Операция -> вызов ядра (fn, args) или ("np", op) для запасного пути."""
    kind = o[0]
    cv = 0
    for i, c in enumerate(ctrls):
        cv |= ((cstate >> i) & 1) << c
    if kind == "c":
        return step(o[3], tuple(ctrls) + tuple(o[1]), cstate | (o[2] << len(ctrls)))
    qs = tuple(o[1])
    pos = np.array(sorted(set(qs) | set(ctrls)), dtype=np.int64)
    if kind == "u":
        M = np.ascontiguousarray(o[2], dtype=np.complex128)
        if not ctrls and len(qs) == 1:
            return (kern.u1_nc, (qs[0], M[0, 0], M[0, 1], M[1, 0], M[1, 1]))
        if not ctrls and len(qs) == 2:
            a, b = qs
            if a > b:
                P = np.array([0, 2, 1, 3])
                M = np.ascontiguousarray(M[np.ix_(P, P)])
                a, b = b, a
            return (kern.u2_nc, (a, b, M))
        if len(qs) == 1:
            return (kern.apply_1q, (qs[0], M[0, 0], M[0, 1], M[1, 0], M[1, 1], pos, cv))
        if len(qs) <= 4:
            return (kern.apply_kq, (_offs(qs), M, pos, cv))
        return ("np", o, ctrls, cstate)
    if kind == "d":
        d = np.asarray(o[2], dtype=np.complex128)
        if len(qs) == 1:
            if d[0] == 1:
                return (kern.apply_phase_mask, (d[1], pos, cv | (1 << qs[0])))
            return (kern.apply_diag1, (qs[0], d[0], d[1], pos, cv))
        if np.all(d[:-1] == 1):
            allbits = cv
            for q in qs:
                allbits |= 1 << q
            return (kern.apply_phase_mask, (d[-1], pos, allbits))
        return (kern.apply_diagk, (np.array(qs, dtype=np.int64), d, pos, cv))
    if kind == "p":
        perm, ph = o[2], o[3]
        if len(qs) == 1 and perm[0] == 1 and ph[0] == 1 and ph[1] == 1:
            if len(ctrls) == 1 and cv:
                return (kern.x_c1, (ctrls[0], qs[0]))
            return (kern.apply_x, (qs[0], pos, cv))
        if len(qs) <= 3:
            k = len(qs)
            M = np.zeros((1 << k, 1 << k), dtype=np.complex128)
            M[perm, np.arange(1 << k)] = ph
            if k == 1:
                return (kern.apply_1q, (qs[0], M[0, 0], M[0, 1], M[1, 0], M[1, 1], pos, cv))
            return (kern.apply_kq, (_offs(qs), M, pos, cv))
        return ("np", o, ctrls, cstate)
    return ("np", o, ctrls, cstate)


def make_plan(ops, do_fuse=True):
    return [step(o) for o in (fuse(ops) if do_fuse else ops)]
