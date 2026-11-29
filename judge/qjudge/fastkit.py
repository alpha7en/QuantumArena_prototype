"""Замена модуля `bank/tools/sakit.py` с тем же интерфейсом, но на быстрых движках v2.

Пакеты задач (`check.py` с функцией `verify(solve, task, kit)`) получают этот модуль как `kit` и не знают,
какой движок под ним. Всё, что не переопределено здесь, берётся из sakit без изменений.
"""
from __future__ import annotations

import math
import os
import sys

import numpy as np

_BANK_TOOLS = os.path.join(os.path.dirname(__file__), "..", "..", "bank", "tools")
sys.path.insert(0, os.path.abspath(_BANK_TOOLS))
import sakit  # noqa: E402

from . import check as _check  # noqa: E402
from . import sim  # noqa: E402
from .ir import lower  # noqa: E402

# всё из sakit по умолчанию
for _name in dir(sakit):
    if not _name.startswith("__"):
        globals()[_name] = getattr(sakit, _name)

TESTS = os.environ.get("QJUDGE_TESTS", "random2")   # стратегия по умолчанию: full | randomK


def unitary(qc):
    N = qc.num_qubits
    return sim.run_batch(lower(qc), N, np.eye(1 << N, dtype=complex))


def check_isometry(qc, W, d_in, d_out, phase="global", tests=None):
    r = _check.check_isometry(qc, W, d_in, d_out, phase, tests or TESTS)
    return r.ok, r.message


# ---------------------------------------------------------------- динамические схемы

def run_dynamic(qc, psi0=None):
    """Перебор ветвей с измерениями, reset и if_else; ветви хранятся столбцами одной матрицы."""
    N, C = qc.num_qubits, qc.num_clbits
    if psi0 is None:
        psi0 = np.zeros(1 << N, dtype=complex)
        psi0[0] = 1
    psi = np.asarray(psi0, dtype=complex).reshape(-1, 1).copy()
    probs = np.ones(1)
    cl = np.zeros((1, max(C, 1)), dtype=np.int8)
    idx = np.arange(1 << N)

    def measure_split(psi, probs, cl, q, c, reset):
        bit = (idx >> q) & 1
        p1 = np.sum(np.abs(psi[bit == 1, :]) ** 2, axis=0)
        p0 = 1 - p1
        cols, ps, cls = [], [], []
        for b, pb in ((0, p0), (1, p1)):
            keep = pb > 1e-12
            if not np.any(keep):
                continue
            part = psi[:, keep] * (bit == b)[:, None]
            part = part / np.sqrt(pb[keep])[None, :]
            if reset and b == 1:
                part = part.reshape([2] * N + [part.shape[1]])
                a0 = [slice(None)] * (N + 1)
                a1 = list(a0)
                a0[N - 1 - q], a1[N - 1 - q] = 0, 1
                t = part[tuple(a1)].copy()
                part[tuple(a1)] = part[tuple(a0)]
                part[tuple(a0)] = t
                part = part.reshape(1 << N, -1)
            cols.append(part)
            ps.append(probs[keep] * pb[keep])
            c2 = cl[keep].copy()
            if c is not None:
                c2[:, c] = b
            cls.append(c2)
        return np.concatenate(cols, axis=1), np.concatenate(ps), np.concatenate(cls)

    def run(circ, qmap, cmap, psi, probs, cl):
        pending = []

        def flush(psi):
            if pending:
                psi = sim.run_batch(pending, N, psi)
                pending.clear()
            return psi

        for inst in circ.data:
            name = inst.operation.name
            if name in ("barrier", "delay"):
                continue
            qs = [qmap[circ.find_bit(q).index] for q in inst.qubits]
            cs = [cmap[circ.find_bit(c).index] for c in inst.clbits]
            if name in ("measure", "reset"):
                psi = flush(psi)
                psi, probs, cl = measure_split(psi, probs, cl, qs[0], cs[0] if cs else None, name == "reset")
            elif name == "if_else":
                psi = flush(psi)
                target, value = inst.operation.condition
                if hasattr(target, "__len__"):
                    got = np.zeros(len(probs), dtype=np.int64)
                    for i, c in enumerate(target):
                        got |= cl[:, cmap[circ.find_bit(c).index]].astype(np.int64) << i
                else:
                    got = cl[:, cmap[circ.find_bit(target).index]].astype(np.int64)
                blocks = inst.operation.blocks
                sel_true = got == int(value)
                parts = []
                for sel, block in ((sel_true, blocks[0]), (~sel_true, blocks[1] if len(blocks) > 1 else None)):
                    if not np.any(sel):
                        continue
                    sp, spr, scl = psi[:, sel], probs[sel], cl[sel]
                    if block is not None:
                        sp, spr, scl = run(block, qs, cs, sp, spr, scl)
                    parts.append((sp, spr, scl))
                psi = np.concatenate([p[0] for p in parts], axis=1)
                probs = np.concatenate([p[1] for p in parts])
                cl = np.concatenate([p[2] for p in parts])
            else:
                sub = QuantumCircuitView(inst, qs)
                pending.extend(lower(sub.qc, sub.qmap))
        psi = flush(psi)
        return psi, probs, cl

    psi, probs, cl = run(qc, list(range(N)), list(range(C)), psi, probs, cl)
    return [(float(probs[j]), psi[:, j], tuple(int(b) for b in cl[j, :C])) for j in range(len(probs))]


class QuantumCircuitView:
    """Однoинструкционная схема для `lower` с отображением кубитов."""

    def __init__(self, inst, qs):
        from qiskit import QuantumCircuit
        k = len(inst.qubits)
        self.qc = QuantumCircuit(k)
        self.qc.append(inst.operation, list(range(k)))
        self.qmap = qs


def distribution(qc, psi0=None):
    out = {}
    for p, _, cl in run_dynamic(qc, psi0):
        key = "".join(str(b) for b in reversed(cl))
        out[key] = out.get(key, 0.0) + p
    return out


def reduced_fidelity(psi, qubits, target, N):
    return sakit.reduced_fidelity(psi, qubits, target, N)


_ = math  # noqa
