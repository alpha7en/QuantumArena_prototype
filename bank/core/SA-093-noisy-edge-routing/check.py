import numpy as np
from qiskit import QuantumCircuit
from qiskit.quantum_info import Operator

_target = QuantumCircuit(3)
_target.cx(0, 2)
TARGET = Operator(_target).data


def verify(solve, task, kit):
    qc = solve()
    ok, msg = kit.check_limits(qc, task, {})
    if not ok:
        return False, msg
    U = Operator(qc).data
    if U.shape != TARGET.shape or abs(np.trace(TARGET.conj().T @ U)) / 8 < 1 - 1e-6:
        return False, "схема не совпадает с CX(0, 2), q1 не возвращён"
    noise = task["noise"]
    try:
        value = kit.process_fidelity(qc, TARGET, noise["model"])
    except ValueError as error:
        return False, str(error)
    return kit.noise_verdict(value, noise["threshold"], "точность процесса")


def direct():
    qc = QuantumCircuit(3)
    qc.cx(0, 2)
    return qc


def via_swaps():
    qc = QuantumCircuit(3)
    for a, b in ((0, 1), (1, 0), (0, 1)):
        qc.cx(a, b)
    qc.cx(1, 2)
    for a, b in ((0, 1), (1, 0), (0, 1)):
        qc.cx(a, b)
    return qc


def q1_not_restored():
    qc = QuantumCircuit(3)
    qc.cx(0, 1)
    qc.cx(1, 2)
    return qc


def packed_swap():
    """SWAP упакован в гейт oracle_swap: три CX под одним шагом шума."""
    sw = QuantumCircuit(2)
    sw.cx(0, 1)
    sw.cx(1, 0)
    sw.cx(0, 1)
    gate = sw.to_gate()
    gate.name = "oracle_swap"
    qc = QuantumCircuit(3)
    qc.append(gate, [0, 1])
    qc.cx(1, 2)
    qc.append(gate, [0, 1])
    return qc


WRONG = {
    "SWAP упакован в гейт oracle_swap": packed_swap,
    "прямой CX по шумной связи": direct,
    "обход двумя SWAP: семь CX": via_swaps,
    "q1 не возвращён": q1_not_restored,
}
