import numpy as np
from qiskit import QuantumCircuit
from qiskit.quantum_info import Statevector

TARGET = np.array([1, 0, 0, 1], dtype=complex) / np.sqrt(2)


def verify(solve, task, kit):
    qc = solve()
    ok, msg = kit.check_limits(qc, task, {})
    if not ok:
        return False, msg
    # без шума: верное состояние (порядок проверок ТЗ: тесты, затем шум)
    psi = Statevector(qc).data
    if abs(np.vdot(TARGET, psi)) ** 2 < 1 - 1e-6:
        return False, "получено не то состояние"
    noise = task["noise"]
    try:
        rho = kit.noisy_run(qc, noise["model"])
    except ValueError as error:
        return False, str(error)
    return kit.noise_verdict(kit.fidelity_to_state(rho, TARGET), noise["threshold"])


def _bell():
    qc = QuantumCircuit(2)
    qc.h(0)
    qc.cx(0, 1)
    return qc


def extra_cx_pair():
    qc = _bell()
    qc.cx(0, 1)
    qc.cx(0, 1)
    return qc


def extra_x_pair():
    qc = QuantumCircuit(2)
    qc.h(0)
    qc.x(1)
    qc.x(1)
    qc.cx(0, 1)
    return qc


def bell_minus():
    qc = _bell()
    qc.z(0)
    return qc


def packed_oracle():
    """H и три CX в одном гейте «oracle»: шум начислился бы один раз вместо четырёх."""
    sub = _bell()
    sub.cx(0, 1)
    sub.cx(0, 1)
    qc = QuantumCircuit(2)
    qc.append(sub.to_gate(label="oracle").copy("oracle"), [0, 1])
    return qc


WRONG = {
    "H и три CX упакованы в один гейт oracle": packed_oracle,
    "лишняя пара CX: без шума верно, с шумом ниже порога": extra_cx_pair,
    "лишняя пара X: без шума верно, с шумом ниже порога": extra_x_pair,
    "состояние со знаком минус": bell_minus,
}
