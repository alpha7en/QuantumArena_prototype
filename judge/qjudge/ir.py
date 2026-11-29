"""Плоское представление схемы для быстрых движков проверки.

Схема Qiskit разворачивается в список операций `Op(kind, qubits, controls, data)`:

* `perm`  — перестановка базисных состояний без фазы: X, CX, CCX, MCX, SWAP, CSWAP;
* `diag`  — диагональная операция: Z, S, T, P, RZ, CZ, CP, CCZ, MCP… (`data` — вектор фаз на целевых
  кубитах, управляющие кубиты вынесены в `controls`);
* `u`     — общая матрица на целевых кубитах (с управляющими кубитами или без);
* `oracle`, `measure`, `reset`, `if_else`, `barrier` — особые инструкции.

Матрицы кэшируются по имени гейта и параметрам: в схеме участника одни и те же гейты повторяются сотни раз,
а `Operator(inst.operation)` в цикле — самая дорогая часть наивной проверки.
"""
from __future__ import annotations

import cmath
import re
import math
from dataclasses import dataclass, field

import numpy as np

SPECIAL = {"barrier", "measure", "reset", "if_else", "delay"}

# Гейты, которые сводятся к «X на цели под управлением» — для них нет комплексной арифметики.
_X_FAMILY = {"x": 0, "cx": 1, "ccx": 2, "c3x": 3, "c4x": 4, "mcx": None, "mcx_gray": None,
             "mcx_vchain": None, "mcx_recursive": None}
_Z_FAMILY = {"z": 0, "cz": 1, "ccz": 2, "mcz": None}
_P_FAMILY = {"p": 0, "cp": 1, "mcphase": None, "mcp": None, "u1": 0, "cu1": 1}
_ONE_Q_DIAG = {
    "id": (1, 1), "s": (1, 1j), "sdg": (1, -1j), "t": (1, cmath.exp(1j * math.pi / 4)),
    "tdg": (1, cmath.exp(-1j * math.pi / 4)),
}
# Гейт → (имя базового однокубитного гейта, число управляющих)
_CONTROLLED_1Q = {"ch": ("h", 1), "cy": ("y", 1), "csx": ("sx", 1), "crx": ("rx", 1), "cry": ("ry", 1),
                  "crz": ("rz", 1), "cs": ("s", 1), "csdg": ("sdg", 1), "cu": ("u", 1), "cu3": ("u3", 1)}


@dataclass(slots=True)
class Op:
    kind: str                      # perm | diag | u | swap | oracle | special
    targets: tuple                 # целевые кубиты (little-endian порядок матрицы)
    controls: tuple = ()
    data: object = None            # матрица 2^k×2^k (u), вектор фаз (diag), имя (special)
    name: str = ""
    ctrl_state: int = -1           # -1: все управляющие в |1>
    blocks: tuple = field(default=())  # для if_else


_MAT_CACHE: dict = {}


def _params_key(op):
    out = []
    for p in op.params:
        try:
            out.append(round(float(p), 15))
        except (TypeError, ValueError):
            return None
    return tuple(out)


def gate_matrix(op) -> np.ndarray:
    key = (op.name, op.num_qubits, _params_key(op))
    if key[2] is not None:
        m = _MAT_CACHE.get(key)
        if m is not None:
            return m
    m = np.asarray(op.to_matrix(), dtype=complex)
    if key[2] is not None and len(_MAT_CACHE) < 50_000:
        _MAT_CACHE[key] = m
    return m


def _ctrl_state(operation, k):
    cs = getattr(operation, "ctrl_state", None)
    if cs is None:
        return -1
    return -1 if cs == (1 << k) - 1 else int(cs)


def lower(qc, qmap=None) -> list[Op]:
    """Развернуть схему Qiskit в список Op. Вложенные пользовательские гейты раскрываются."""
    if qmap is None:
        qmap = list(range(qc.num_qubits))
    ops: list[Op] = []
    for inst in qc.data:
        operation = inst.operation
        name = re.sub(r"_o\d+$", "", operation.name)
        qs = tuple(qmap[qc.find_bit(q).index] for q in inst.qubits)
        if name == "barrier" or name == "delay":
            continue
        if name in ("measure", "reset"):
            cs = tuple(qc.find_bit(c).index for c in inst.clbits)
            ops.append(Op("special", qs, (), cs, name))
            continue
        if name == "if_else":
            ops.append(Op("special", qs, (), inst, name))
            continue
        if name.startswith("oracle"):
            # Настоящий оператор подставляет доверенная сторона: раскрываем определение (обычно это
            # перестановка из CX/X — быстрее любой матрицы), иначе берём матрицу.
            definition = None if type(operation).__name__ == "UnitaryGate" else getattr(operation, "definition", None)
            if definition is not None:
                ops.extend(lower(definition, list(qs)))
            else:
                ops.append(Op("u", qs, (), gate_matrix(operation), name))
            continue
        if name == "swap":
            ops.append(Op("swap", qs, (), None, name))
            continue
        if name == "cswap":
            ops.append(Op("swap", qs[1:], qs[:1], None, name))
            continue
        if name in _X_FAMILY:
            k = len(qs) - 1
            cst = _ctrl_state(operation, k) if k else -1
            ops.append(Op("perm", qs[-1:], qs[:-1], None, name, cst))
            continue
        if name in _Z_FAMILY:
            k = len(qs) - 1
            ops.append(Op("diag", qs[-1:], qs[:-1], np.array([1, -1], dtype=complex), name))
            continue
        if name in _P_FAMILY:
            lam = float(operation.params[0])
            k = len(qs) - 1
            ops.append(Op("diag", qs[-1:], qs[:-1], np.array([1, cmath.exp(1j * lam)]), name))
            continue
        if name in _ONE_Q_DIAG:
            ops.append(Op("diag", qs, (), np.array(_ONE_Q_DIAG[name], dtype=complex), name))
            continue
        if name == "rz":
            th = float(operation.params[0])
            ops.append(Op("diag", qs, (), np.array([cmath.exp(-0.5j * th), cmath.exp(0.5j * th)]), name))
            continue
        if name == "rzz":
            th = float(operation.params[0])
            a, b = cmath.exp(-0.5j * th), cmath.exp(0.5j * th)
            ops.append(Op("diag", qs, (), np.array([a, b, b, a]), name))
            continue
        if name in _CONTROLLED_1Q and operation.num_qubits == 2:
            full = gate_matrix(operation)
            cst = _ctrl_state(operation, 1)
            c = 1 if cst == -1 else cst & 1
            on, off = [c, c | 2], [1 - c, (1 - c) | 2]
            m = full[np.ix_(on, on)]
            if not np.allclose(full[np.ix_(off, off)], np.eye(2)):
                ops.append(Op("u", qs, (), full, name))
            elif np.allclose(m, np.diag(np.diag(m))):
                ops.append(Op("diag", qs[1:], qs[:1], np.diag(m).copy(), name, cst))
            else:
                ops.append(Op("u", qs[1:], qs[:1], m, name, cst))
            continue
        if operation.num_qubits == 1:
            try:
                m = gate_matrix(operation)
            except Exception:  # noqa: BLE001 — некоторые инструкции без матрицы
                m = None
            if m is not None:
                if abs(m[0, 1]) < 1e-15 and abs(m[1, 0]) < 1e-15:
                    ops.append(Op("diag", qs, (), np.diag(m).copy(), name))
                else:
                    ops.append(Op("u", qs, (), m, name))
                continue
        # Многокубитный гейт: пробуем матрицу, иначе раскрываем определение.
        m = None
        if operation.num_qubits <= 4:
            try:
                m = gate_matrix(operation)
            except Exception:  # noqa: BLE001
                m = None
        if m is not None:
            d = np.diag(m)
            if np.allclose(m, np.diag(d)):
                ops.append(Op("diag", qs, (), d.copy(), name))
            else:
                ops.append(Op("u", qs, (), m, name))
            continue
        definition = getattr(operation, "definition", None)
        if definition is None:
            raise ValueError(f"нет матрицы и определения у гейта {name}")
        ops.extend(lower(definition, list(qs)))
    return ops


def is_classical(ops) -> bool:
    """Схема из перестановок и диагональных фаз: её матрица мономиальная, базис переходит в базис."""
    return all(o.kind in ("perm", "swap", "diag") for o in ops)


def has_special(ops) -> bool:
    return any(o.kind in ("special", "oracle") for o in ops)
