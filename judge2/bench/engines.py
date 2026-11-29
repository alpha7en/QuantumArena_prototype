"""Сравнение движков симуляции на типичных схемах: Qiskit Operator / Statevector, Aer, judge2.

    OMP_NUM_THREADS=1 python -m judge2.bench.engines
Каждое число — медиана из нескольких запусков, в миллисекундах, один поток.
"""
import math
import statistics
import time

import numpy as np
from qiskit import QuantumCircuit
from qiskit.quantum_info import Operator, Statevector

from judge2 import sim
from judge2.ir import lower


def qft(n):
    qc = QuantumCircuit(n)
    for i in reversed(range(n)):
        qc.h(i)
        for j in reversed(range(i)):
            qc.cp(math.pi / 2 ** (i - j), j, i)
    for i in range(n // 2):
        qc.swap(i, n - 1 - i)
    return qc


def clifford_t(n, seed=1):
    rng = np.random.default_rng(seed)
    qc = QuantumCircuit(n)
    for _ in range(12 * n):
        r = rng.random()
        if r < 0.3:
            qc.h(int(rng.integers(n)))
        elif r < 0.5:
            qc.t(int(rng.integers(n)))
        elif r < 0.6:
            qc.s(int(rng.integers(n)))
        else:
            a, b = rng.choice(n, 2, replace=False)
            qc.cx(int(a), int(b))
    return qc


def adder(n):
    """Сумматор Cuccaro на 2m+1 кубитах (m = (n-1)//2)."""
    m = (n - 1) // 2
    qc = QuantumCircuit(2 * m + 1)
    carry = [2 * m] + list(range(m))
    for i in range(m):
        qc.cx(i, m + i)
        qc.cx(i, carry[i])
        qc.ccx(carry[i], m + i, i)
    for i in reversed(range(m)):
        qc.ccx(carry[i], m + i, i)
        qc.cx(i, carry[i])
        qc.cx(carry[i], m + i)
    return qc


def timeit(fn, reps=5, budget=2.0):
    out = []
    t_end = time.perf_counter() + budget
    for _ in range(reps):
        t = time.perf_counter()
        fn()
        out.append(time.perf_counter() - t)
        if time.perf_counter() > t_end:
            break
    return 1000 * statistics.median(out)


def main():
    try:
        from qiskit_aer import AerSimulator
        aer = AerSimulator(method="statevector", max_parallel_threads=1)
    except Exception:
        aer = None
    from judge2 import kern
    kern.warmup()
    rows = []
    for fam, make in (("QFT", qft), ("Clifford+T", clifford_t), ("сумматор", adder)):
        for n in (6, 8, 10, 12, 16, 20):
            qc = make(n)
            N = qc.num_qubits
            g = len(qc.data)
            r = {"схема": fam, "n": N, "гейтов": g}
            r["lower"] = timeit(lambda: lower(qc))
            prog = lower(qc)
            r["Qiskit Operator"] = timeit(lambda: Operator(qc)) if N <= 12 else None
            r["Qiskit Statevector"] = timeit(lambda: Statevector.from_label("0" * N).evolve(qc))
            if aer is not None:
                qa = qc.copy()
                qa.save_statevector()
                r["Aer (1 вход)"] = timeit(lambda: aer.run(qa, shots=1).result())
            r["judge2-numpy 1 вход"] = timeit(lambda: sim.run_unitary_np(prog, sim.basis_columns(N, [0])))
            r["judge2 1 вход"] = timeit(lambda: sim.run_unitary(prog, sim.basis_columns(N, [0])))
            r["judge2 16 входов"] = timeit(lambda: sim.run_unitary(prog, sim.basis_columns(N, range(16))))
            r["judge2 все входы"] = timeit(lambda: sim.unitary(prog)) if N <= 12 else None
            rows.append(r)
            print(r, flush=True)
    keys = list(rows[0])
    print("\n| " + " | ".join(keys) + " |")
    print("|" + "---|" * len(keys))
    for r in rows:
        print("| " + " | ".join("—" if r[k] is None else (f"{r[k]:.2f}" if isinstance(r[k], float) else str(r[k]))
                                for k in keys) + " |")


if __name__ == "__main__":
    main()
