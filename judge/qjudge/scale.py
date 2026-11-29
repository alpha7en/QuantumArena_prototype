"""Как время проверки растёт с числом кубитов: Qiskit Statevector против движков v2.

    python -m qjudge.scale     # → judge/results/scale.json
"""
from __future__ import annotations

import json
import os
import time

import numpy as np
from qiskit import QuantumCircuit
from qiskit.quantum_info import Statevector

from . import check as chk
from . import exact, sim
from .ir import lower

OUT = os.path.join(os.path.dirname(__file__), "..", "results")


def layered(n, layers=6, seed=0):
    """Типичная «задачная» схема: слои однокубитных поворотов и CX-лестницы, ~layers·2n гейтов."""
    rng = np.random.default_rng(seed)
    qc = QuantumCircuit(n)
    for _ in range(layers):
        for q in range(n):
            qc.ry(float(rng.uniform(0, 3)), q)
        for q in range(n - 1):
            qc.cx(q, q + 1)
    return qc


def adder(n):
    """Сумматор-«пульсация» (Cuccaro) на 2n+2 кубитах: только X/CX/CCX — классическая схема."""
    qc = QuantumCircuit(2 * n + 2)
    a = list(range(1, 2 * n, 2))
    b = list(range(2, 2 * n + 1, 2))
    c0, z = 0, 2 * n + 1

    def maj(x, y, w):
        qc.cx(w, y)
        qc.cx(w, x)
        qc.ccx(x, y, w)

    def uma(x, y, w):
        qc.ccx(x, y, w)
        qc.cx(w, x)
        qc.cx(x, y)
    maj(c0, b[0], a[0])
    for i in range(1, n):
        maj(a[i - 1], b[i], a[i])
    qc.cx(a[n - 1], z)
    for i in range(n - 1, 0, -1):
        uma(a[i - 1], b[i], a[i])
    uma(c0, b[0], a[0])
    return qc


def ghz(n):
    qc = QuantumCircuit(n)
    qc.h(0)
    for i in range(1, n):
        qc.cx(i - 1, i)
    return qc


def t(fn, reps=3):
    best = 1e9
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


def main():
    out = {"statevector": [], "classical": [], "clifford": []}
    for n in (8, 12, 16, 18, 20, 22, 24):
        qc = layered(n)
        ops = lower(qc)
        x = np.zeros((1 << n, 2), dtype=complex)
        x[0, 0] = 1
        x[:, 1] = 1 / np.sqrt(1 << n)
        tq = t(lambda: (Statevector(x[:, 0]).evolve(qc), Statevector(x[:, 1]).evolve(qc)), reps=1 if n >= 22 else 3)
        tv = t(lambda: sim.run_batch(ops, n, x), reps=1 if n >= 22 else 3)
        row = {"n": n, "gates": len(qc.data), "qiskit_2inputs_s": tq, "v2_2inputs_s": tv,
               "memory_mb": (1 << n) * 16 * 2 / 2 ** 20}
        out["statevector"].append(row)
        print(row, flush=True)
    for n in (4, 8, 16, 32, 64, 128, 256):
        qc = adder(n)
        r = None
        tt = t(lambda: exact.classical_check(qc, qc, 2 * n + 1, 2 * n + 2, "global", k=256))
        r = exact.classical_check(qc, qc, 2 * n + 1, 2 * n + 2, "global", k=256)
        row = {"n_bits": n, "qubits": 2 * n + 2, "gates": len(qc.data), "time_s": tt, "eps": r.eps, "guarantee": r.guarantee}
        out["classical"].append(row)
        print(row, flush=True)
    for n in (16, 64, 256, 1024):
        a, b = ghz(n), ghz(n)
        tt = t(lambda: exact.clifford_check(a, b, "eq0_phase"))
        out["clifford"].append({"n": n, "time_s": tt})
        print(n, tt, flush=True)
    json.dump(out, open(os.path.join(OUT, "scale.json"), "w"), indent=1)


_ = chk  # noqa

if __name__ == "__main__":
    main()
