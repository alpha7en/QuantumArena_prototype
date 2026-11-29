import math

import numpy as np
from qiskit import QuantumCircuit

from judge2 import proof


def rand_ct(n, g, rng):
    qc = QuantumCircuit(n)
    for _ in range(g):
        r = rng.random()
        q = int(rng.integers(n))
        if r < 0.5:
            getattr(qc, rng.choice(["h", "t", "tdg", "s", "x", "z"]))(q)
        elif r < 0.85:
            a, b = (int(x) for x in rng.choice(n, 2, replace=False))
            getattr(qc, rng.choice(["cx", "cz", "swap"]))(a, b)
        elif n >= 3:
            a, b, c = (int(x) for x in rng.choice(n, 3, replace=False))
            getattr(qc, rng.choice(["ccx", "ccz"]))(a, b, c)
    return qc


def test_mle_fold_matches_bruteforce():
    rng = np.random.default_rng(1)
    n = 5
    A = rng.integers(0, proof.P, 1 << n)
    z = [int(x) for x in rng.integers(0, proof.P, n)]
    for keep in ([], [2], [0, 3], [4, 1, 2]):
        got = proof.fold_except(A, n, z, keep)
        for j in range(1 << len(keep)):
            pt = list(z)
            for a, q in enumerate(keep):
                pt[q] = (j >> a) & 1
            want = 0
            for x in range(1 << n):
                w = 1
                for i in range(n):
                    w = w * (pt[i] if (x >> i) & 1 else (1 - pt[i])) % proof.P
                want = (want + w * int(A[x])) % proof.P
            assert int(got[j]) == want


def test_honest_tampered_and_equivalence():
    rng = np.random.default_rng(2)
    for seed in range(6):
        n = 3 + seed % 3
        qc = rand_ct(n, 25, rng)
        z = [int(x) for x in rng.integers(0, proof.P, n)]
        v, msgs = proof.prove(qc, z)
        ops = proof.circuit_ops(qc)
        assert proof.verify(ops, n, z, v, msgs)
        bad = [list(m) for m in msgs]
        bad[len(bad) // 2][0] = (bad[len(bad) // 2][0] + 1) % proof.P
        assert not proof.verify(ops, n, z, v, bad)
        assert not proof.verify(ops, n, z, (v + 1) % proof.P, msgs)
    # GHZ двумя способами равны; с лишним T на кубите в |1> — фаза; с лишним H — не равны
    a = QuantumCircuit(4)
    a.h(0)
    for i in range(1, 4):
        a.cx(i - 1, i)
    b = QuantumCircuit(4)
    b.h(0)
    for i in range(1, 4):
        b.cx(0, i)
    assert proof.equal_up_to_phase(a, b)["equal"]
    c = b.copy()
    c.h(2)
    r = proof.equal_up_to_phase(a, c)
    assert r["proofs_valid"] and not r["equal"]
