"""Ядро judge2 против Qiskit Operator на случайных схемах из стандартных гейтов."""
import math

import numpy as np
import pytest
from qiskit import QuantumCircuit
from qiskit.circuit.library import UnitaryGate
from qiskit.quantum_info import Operator, random_unitary

from judge2 import sim
from judge2.ir import lower

G1 = ["h", "x", "y", "z", "s", "sdg", "t", "tdg", "sx", "sxdg"]
G1P = ["rx", "ry", "rz", "p"]
G2 = ["cx", "cz", "cy", "ch", "swap", "iswap", "ecr", "cs", "csx", "dcx"]
G2P = ["cp", "crx", "cry", "crz", "rxx", "ryy", "rzz", "rzx"]


def random_circuit(n, depth, rng):
    qc = QuantumCircuit(n)
    qc.global_phase = rng.uniform(0, 2 * math.pi)
    for _ in range(depth):
        r = rng.random()
        if r < 0.3:
            getattr(qc, rng.choice(G1))(int(rng.integers(n)))
        elif r < 0.45:
            getattr(qc, rng.choice(G1P))(rng.uniform(-4, 4), int(rng.integers(n)))
        elif r < 0.65 and n >= 2:
            a, b = rng.choice(n, 2, replace=False)
            getattr(qc, rng.choice(G2))(int(a), int(b))
        elif r < 0.8 and n >= 2:
            a, b = rng.choice(n, 2, replace=False)
            getattr(qc, rng.choice(G2P))(rng.uniform(-4, 4), int(a), int(b))
        elif r < 0.88 and n >= 3:
            a, b, c = rng.choice(n, 3, replace=False)
            [qc.ccx, qc.ccz, qc.cswap][int(rng.integers(3))](int(a), int(b), int(c))
        elif r < 0.93 and n >= 3:
            k = int(rng.integers(2, n))
            qs = [int(x) for x in rng.choice(n, k + 1, replace=False)]
            qc.mcx(qs[:-1], qs[-1])
        elif r < 0.96 and n >= 2:
            k = int(rng.integers(1, n))
            qs = [int(x) for x in rng.choice(n, k + 1, replace=False)]
            qc.mcp(rng.uniform(-4, 4), qs[:-1], qs[-1])
        elif n >= 2:
            qs = [int(x) for x in rng.choice(n, 2, replace=False)]
            qc.append(UnitaryGate(random_unitary(4, seed=int(rng.integers(1 << 30))).data), qs)
    return qc


@pytest.mark.parametrize("seed", range(40))
def test_random_against_qiskit(seed):
    rng = np.random.default_rng(seed)
    n = int(rng.integers(1, 7))
    qc = random_circuit(n, 40, rng)
    U = sim.unitary(qc)
    assert np.allclose(U, Operator(qc).data, atol=1e-10)


def test_controlled_states_and_custom_gates():
    qc = QuantumCircuit(4)
    qc.mcx([0, 2], 3, ctrl_state="01")
    sub = QuantumCircuit(2)
    sub.h(0)
    sub.cx(0, 1)
    sub.t(1)
    g = sub.to_gate()
    qc.append(g, [3, 1])
    qc.append(g.control(1, ctrl_state=0), [2, 0, 3])
    perm = np.zeros((8, 8))
    for x in range(8):
        perm[(x * 3 + 1) % 8, x] = 1
    qc.append(UnitaryGate(perm), [1, 3, 0])
    qc.append(UnitaryGate(np.diag(np.exp(1j * np.arange(8)))), [2, 0, 1])
    assert np.allclose(sim.unitary(qc), Operator(qc).data, atol=1e-10)


def test_terminal_and_dynamic_distribution():
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "bank", "tools"))
    import sakit
    rng = np.random.default_rng(3)
    for seed in range(10):
        qc = random_circuit(4, 25, np.random.default_rng(seed))
        qc.add_register(__import__("qiskit").ClassicalRegister(4))
        qc.measure(range(4), range(4))
        d1, d2 = sakit.distribution(qc), sim.distribution(qc)
        for k in set(d1) | set(d2):
            assert abs(d1.get(k, 0) - d2.get(k, 0)) < 1e-9
    # измерение в середине, reset и условие
    qc = QuantumCircuit(3, 2)
    qc.h(0)
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.ry(0.7, 2)
    with qc.if_test((qc.clbits[0], 1)):
        qc.x(1)
        qc.h(2)
    qc.reset(0)
    qc.h(0)
    qc.measure(2, 1)
    with qc.if_test((qc.clbits[1], 0)):
        qc.rz(0.3, 0)
    d1, d2 = sakit.distribution(qc), sim.distribution(qc)
    assert set(d1) == set(d2)
    for k in d1:
        assert abs(d1[k] - d2[k]) < 1e-9
    b1 = sorted((round(p, 9), cl) for p, _, cl in sakit.run_dynamic(qc))
    from judge2 import kit
    b2 = sorted((round(p, 9), cl) for p, _, cl in kit.run_dynamic(qc))
    assert b1 == b2
