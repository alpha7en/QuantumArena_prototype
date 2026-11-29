"""Время доказывающего и проверяющего в прототипе judge2.proof против прямой симуляции.

    OMP_NUM_THREADS=1 python -m judge2.bench.proof_bench
"""
import time

import numpy as np

from judge2 import kern, proof, sim
from judge2.ir import lower
from judge2.tests.test_proof import rand_ct


def main():
    kern.warmup()
    rng = np.random.default_rng(0)
    print("| n | гейтов | доказывающий, с | проверяющий, мс | размер доказательства, элементов поля | прямая симуляция judge2, мс |")
    print("|---|---|---|---|---|---|")
    for n in (8, 12, 16, 20, 22):
        qc = rand_ct(n, 6 * n, rng)
        z = [int(x) for x in rng.integers(0, proof.P, n)]
        t = time.perf_counter()
        v, msgs = proof.prove(qc, z)
        tp = time.perf_counter() - t
        ops = proof.circuit_ops(qc)
        t = time.perf_counter()
        ok = proof.verify(ops, n, z, v, msgs)
        tv = time.perf_counter() - t
        assert ok
        prog = lower(qc)
        t = time.perf_counter()
        sim.run_unitary(prog, sim.basis_columns(n, [0]))
        ts = time.perf_counter() - t
        print(f"| {n} | {len(ops)} | {tp:.2f} | {1000 * tv:.2f} | {sum(len(m) for m in msgs)} | {1000 * ts:.2f} |",
              flush=True)


if __name__ == "__main__":
    main()
