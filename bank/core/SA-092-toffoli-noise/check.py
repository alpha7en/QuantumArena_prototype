import numpy as np
from qiskit import QuantumCircuit
from qiskit.quantum_info import Operator

_ccx = QuantumCircuit(3)
_ccx.ccx(0, 1, 2)
TARGET = Operator(_ccx).data


def verify(solve, task, kit):
    qc = solve()
    ok, msg = kit.check_limits(qc, task, {})
    if not ok:
        return False, msg
    U = Operator(qc).data
    overlap = abs(np.trace(TARGET.conj().T @ U)) / 8
    if overlap < 1 - 1e-6:
        return False, "схема не совпадает с CCX"
    noise = task["noise"]
    try:
        value = kit.process_fidelity(qc, TARGET, noise["model"])
    except ValueError as error:
        return False, str(error)
    return kit.noise_verdict(value, noise["threshold"], "точность процесса")


def _six():
    qc = QuantumCircuit(3)
    qc.h(2)
    qc.cx(1, 2)
    qc.tdg(2)
    qc.cx(0, 2)
    qc.t(2)
    qc.cx(1, 2)
    qc.tdg(2)
    qc.cx(0, 2)
    qc.t(1)
    qc.t(2)
    qc.h(2)
    qc.cx(0, 1)
    qc.t(0)
    qc.tdg(1)
    qc.cx(0, 1)
    return qc


def eight_cx():
    """Через управляемый sqrt(X): V = H T H с точностью до фазы; CV и CV^dagger по 2 CX каждый."""
    qc = QuantumCircuit(3)

    def cv(c, t, dagger=False):
        # CV = (I ⊗ H) · CP(±π/2) · (I ⊗ H), CP(φ) = две CX и три фазы
        phi = -np.pi / 2 if dagger else np.pi / 2
        qc.h(t)
        if phi > 0:
            qc.t(c)
            qc.t(t)
            qc.cx(c, t)
            qc.tdg(t)
            qc.cx(c, t)
        else:
            qc.tdg(c)
            qc.tdg(t)
            qc.cx(c, t)
            qc.t(t)
            qc.cx(c, t)
        qc.h(t)

    cv(1, 2)
    qc.cx(0, 1)
    cv(1, 2, dagger=True)
    qc.cx(0, 1)
    cv(0, 2)
    return qc


def swapped_t():
    qc = QuantumCircuit(3)
    qc.h(2)
    qc.cx(1, 2)
    qc.t(2)
    qc.cx(0, 2)
    qc.tdg(2)
    qc.cx(1, 2)
    qc.t(2)
    qc.cx(0, 2)
    qc.tdg(1)
    qc.tdg(2)
    qc.h(2)
    qc.cx(0, 1)
    qc.tdg(0)
    qc.t(1)
    qc.cx(0, 1)
    qc.s(0)
    return qc


WRONG = {
    "восемь CX через управляемый sqrt(X): ниже порога": eight_cx,
    "T и T† перепутаны": swapped_t,
}
