import numpy as np
from qiskit import QuantumCircuit
from qiskit.quantum_info import Statevector

N = 8
TARGET = np.zeros(2 ** N, dtype=complex)
TARGET[0] = TARGET[-1] = 1 / np.sqrt(2)


def verify(solve, task, kit):
    qc = solve()
    ok, msg = kit.check_limits(qc, task, {})
    if not ok:
        return False, msg
    psi = Statevector(qc).data
    if abs(np.vdot(TARGET, psi)) ** 2 < 1 - 1e-6:
        return False, "получено не состояние GHZ"
    noise = task["noise"]
    try:
        rho = kit.noisy_run(qc, noise["model"])
    except ValueError as error:
        return False, str(error)
    return kit.noise_verdict(kit.fidelity_to_state(rho, TARGET), noise["threshold"])


def chain():
    qc = QuantumCircuit(N)
    qc.h(0)
    for i in range(N - 1):
        qc.cx(i, i + 1)
    return qc


def star():
    qc = QuantumCircuit(N)
    qc.h(0)
    for i in range(1, N):
        qc.cx(0, i)
    return qc


def no_hadamard():
    qc = QuantumCircuit(N)
    qc.cx(0, 1)
    qc.cx(0, 2)
    qc.cx(1, 3)
    for i in range(4):
        qc.cx(i, i + 4)
    return qc


WRONG = {
    "цепочка CX: восемь слоёв простоя": chain,
    "звезда CX: восемь слоёв простоя": star,
    "без H: нулевое состояние": no_hadamard,
}
