"""Перевод схемы Qiskit в плоский список операций для быстрого симулятора judge2.sim.

Соглашения банка: кубит q — бит q индекса базиса (little-endian), как в Qiskit.

Операции (кортежи, чтобы цикл симуляции был дешёвым):
  ("u", qubits, M)                 плотная матрица 2^k x 2^k, бит a индекса матрицы — кубит qubits[a]
  ("d", qubits, diag)              диагональная матрица (вектор длины 2^k)
  ("p", qubits, perm, phase)       перестановка с фазами: |x> -> phase[x] |perm[x]> на подрегистре
  ("c", controls, state, op)       управляемая операция: op применяется там, где биты controls == state
  ("m", q, c)                      измерение кубита q в бит c
  ("r", q)                         reset кубита q
  ("if", clbits, value, then, else) условный блок (then/else — списки операций)
Глобальная фаза схемы собирается отдельно.
"""
from __future__ import annotations

import cmath
import hashlib
import math

import numpy as np

SKIP = {"barrier", "delay", "id", "store"}
X2 = np.array([[0, 1], [1, 0]], dtype=complex)


class Unsupported(Exception):
    """Инструкция, которую ядро не умеет симулировать (вердикт UM, без штрафа)."""


_MAT_CACHE: dict = {}
_OBJ_CACHE: dict = {}


def _params_key(op):
    out = []
    for p in op.params:
        try:
            out.append(round(float(p), 15))
        except (TypeError, ValueError):
            return None
    return tuple(out)


def _matrix(op):
    """Матрица стандартного гейта с кэшем по (имя, параметры); для UnitaryGate — по объекту."""
    pk = _params_key(op) if op.name != "unitary" and not hasattr(op, "_judge_kind") else None
    key = (op.name, op.num_qubits, pk) if pk is not None else None
    if key is not None and key in _MAT_CACHE:
        return _MAT_CACHE[key]
    try:
        m = np.asarray(op.to_matrix(), dtype=complex)
    except Exception:
        return None
    if key is not None and op.name not in ("unitary", "oracle") and len(_MAT_CACHE) < 4096:
        _MAT_CACHE[key] = m
    return m


def classify(qubits, m, tol=1e-12):
    """Плотная матрица -> операция с быстрым путём (диагональ или перестановка), если возможно."""
    k = len(qubits)
    dim = 1 << k
    if k == 1:
        if abs(m[0, 1]) < tol and abs(m[1, 0]) < tol:
            return ("d", qubits, np.array([m[0, 0], m[1, 1]]))
        return ("u", qubits, m)
    absm = np.abs(m)
    nz = absm > tol
    if (nz.sum(axis=0) == 1).all() and (nz.sum(axis=1) == 1).all():
        perm = nz.argmax(axis=0)
        phase = m[perm, np.arange(dim)]
        if (perm == np.arange(dim)).all():
            return ("d", qubits, phase)
        return ("p", qubits, perm.astype(np.int64), phase)
    return ("u", qubits, m)


def _controlled(op, qs):
    nc = op.num_ctrl_qubits
    ctrls, targ = tuple(qs[:nc]), tuple(qs[nc:])
    base = op.base_gate
    state = int(op.ctrl_state)
    if base.name == "x" and len(targ) == 1:
        inner = ("p", targ, np.array([1, 0]), np.ones(2, dtype=complex))
    else:
        bm = _matrix(base)
        if bm is None:
            sub = lower_ops(base.definition, list(targ), [], [0.0]) if base.definition is not None else None
            if sub is None:
                raise Unsupported(f"управляемый гейт {op.name} без матрицы")
            return [("c", ctrls, state, o) for o in sub]
        inner = classify(targ, bm)
    return [("c", ctrls, state, inner)]


def lower_ops(circ, qmap, cmap, gphase):
    """Рекурсивный обход circ.data. qmap/cmap — номера кубитов и битов во внешней схеме."""
    qidx = {q: i for i, q in enumerate(circ.qubits)}
    cidx = {c: i for i, c in enumerate(circ.clbits)}
    try:
        gphase[0] += float(circ.global_phase)
    except TypeError as e:
        raise Unsupported("несвязанный параметр в глобальной фазе") from e
    out = []
    for inst in circ.data:
        op = inst.operation
        name = op.name
        if name in SKIP:
            continue
        qs = tuple(qmap[qidx[q]] for q in inst.qubits)
        if name == "measure":
            out.append(("m", qs[0], cmap[cidx[inst.clbits[0]]]))
            continue
        if name == "reset":
            out.append(("r", qs[0]))
            continue
        if name == "if_else":
            target, value = op.condition
            if hasattr(target, "__len__") and not isinstance(target, str):
                bits = tuple(cmap[cidx[c]] for c in target)
            else:
                bits = (cmap[cidx[target]],)
            cs = [cmap[cidx[c]] for c in inst.clbits]
            blocks = []
            for b in op.blocks:
                if b is None:
                    blocks.append([])
                else:
                    blocks.append(lower_ops(b, list(qs), cs, gphase))
            if len(blocks) == 1:
                blocks.append([])
            out.append(("if", bits, int(value), blocks[0], blocks[1]))
            continue
        if name in ("for_loop", "while_loop", "switch_case", "box"):
            raise Unsupported(f"инструкция {name} пока не поддерживается")
        if getattr(op, "_directive", False):
            continue
        if not hasattr(op, "num_qubits") or op.num_clbits:
            raise Unsupported(f"инструкция {name}")
        cached = _OBJ_CACHE.get(id(op))
        if cached is not None and cached[0] is op:
            proto = cached[1]
            out.extend(_remap(o, cached[2], qs) for o in proto)
            continue
        if getattr(op, "num_ctrl_qubits", 0) and hasattr(op, "base_gate"):
            ops = _controlled(op, qs)
            out.extend(ops)
            continue
        m = _matrix(op) if op.num_qubits <= 12 else None
        if m is not None:
            o = classify(qs, m)
            if name in ("unitary", "oracle") or op.num_qubits > 3:
                _OBJ_CACHE[id(op)] = (op, [o], qs)
                if len(_OBJ_CACHE) > 256:
                    _OBJ_CACHE.pop(next(iter(_OBJ_CACHE)))
            out.append(o)
            continue
        if op.definition is None:
            raise Unsupported(f"гейт {name} без матрицы и определения")
        out.extend(lower_ops(op.definition, list(qs), [], gphase))
    return out


def _remap(o, old, new):
    mp = dict(zip(old, new))
    if o[0] in ("u", "d"):
        return (o[0], tuple(mp[q] for q in o[1]), o[2])
    if o[0] == "p":
        return ("p", tuple(mp[q] for q in o[1]), o[2], o[3])
    return o


class Program:
    """Схема в виде плоского списка операций."""

    __slots__ = ("n", "ncl", "ops", "phase", "dynamic", "terminal", "plan")

    def __init__(self, n, ncl, ops, phase):
        self.n, self.ncl, self.ops, self.phase = n, ncl, ops, phase
        self.plan = None
        self.dynamic = any(o[0] in ("m", "r", "if") for o in ops)
        self.terminal = self.dynamic and _terminal_only(ops)

    def unitary_ops(self):
        return [o for o in self.ops if o[0] not in ("m",)]

    def digest(self):
        """Хэш содержимого: одинаковые схемы дают одинаковый ключ кэша."""
        h = hashlib.blake2b(digest_size=16)
        h.update(f"{self.n},{self.ncl},{self.phase:.12f}".encode())
        _hash_ops(h, self.ops)
        return h.hexdigest()


def _hash_ops(h, ops):
    for o in ops:
        h.update(o[0].encode())
        if o[0] in ("u", "d"):
            h.update(repr(o[1]).encode())
            h.update(np.round(np.asarray(o[2]), 12).tobytes())
        elif o[0] == "p":
            h.update(repr(o[1]).encode())
            h.update(o[2].tobytes())
            h.update(np.round(o[3], 12).tobytes())
        elif o[0] == "c":
            h.update(repr((o[1], o[2])).encode())
            _hash_ops(h, [o[3]])
        elif o[0] == "if":
            h.update(repr((o[1], o[2])).encode())
            _hash_ops(h, o[3])
            h.update(b"|")
            _hash_ops(h, o[4])
        else:
            h.update(repr(o[1:]).encode())


def _terminal_only(ops):
    """Все измерения в конце: после измерения кубит больше не трогают, условий и reset нет."""
    measured = set()
    for o in ops:
        if o[0] in ("r", "if"):
            return False
        if o[0] == "m":
            measured.add(o[1])
            continue
        if measured.intersection(_touched(o)):
            return False
    return True


def _touched(o):
    if o[0] in ("u", "d", "p"):
        return set(o[1])
    if o[0] == "c":
        return set(o[1]) | _touched(o[3])
    return set()


def lower(qc) -> Program:
    gphase = [0.0]
    ops = lower_ops(qc, list(range(qc.num_qubits)), list(range(qc.num_clbits)), gphase)
    return Program(qc.num_qubits, qc.num_clbits, ops, gphase[0])


def phase_factor(prog):
    return cmath.exp(1j * prog.phase) if prog.phase else 1.0


__all__ = ["lower", "Program", "Unsupported", "classify", "phase_factor", "math"]
