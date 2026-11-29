import numpy as np
from qiskit import QuantumCircuit
from qiskit.circuit.random import random_circuit
from qiskit.quantum_info import Operator

from qjudge.ir import lower, is_classical
from qjudge.sim import run_batch, run_classical


def test_random_circuits_match_operator():
    rng = np.random.default_rng(1)
    for seed in range(60):
        n = int(rng.integers(1, 7))
        qc = random_circuit(n, depth=8, max_operands=min(3, n), seed=seed)
        U = Operator(qc).data
        ops = lower(qc)
        out = run_batch(ops, n, np.eye(2 ** n, dtype=complex))
        assert np.allclose(out, U, atol=1e-9), (seed, n)


def test_controlled_and_multi():
    qc = QuantumCircuit(5)
    qc.h(range(5)); qc.mcx([0, 1, 3], 4); qc.ccz(0, 2, 4); qc.cswap(1, 2, 3); qc.cp(0.3, 4, 0)
    qc.rzz(0.7, 1, 3); qc.cry(0.4, 2, 0); qc.iswap(0, 4); qc.x(2, ctrl_state=None) if False else None
    qc.append(QuantumCircuit(3, name="blk").to_gate(), [0, 1, 2])
    U = Operator(qc).data
    assert np.allclose(run_batch(lower(qc), 5, np.eye(32, dtype=complex)), U, atol=1e-9)


def test_classical_engine():
    qc = QuantumCircuit(6)
    qc.x(0); qc.cx(0, 3); qc.ccx(0, 3, 5); qc.swap(1, 2); qc.mcx([0, 5], 1); qc.t(1); qc.cz(1, 2)
    qc.cp(0.9, 3, 4); qc.cx(4, 0, ctrl_state=0)
    ops = lower(qc)
    assert is_classical(ops)
    U = Operator(qc).data
    xs = np.arange(64)
    y, ph = run_classical(ops, xs)
    M = np.zeros((64, 64), dtype=complex)
    M[y, xs] = ph
    assert np.allclose(M, U, atol=1e-12)
