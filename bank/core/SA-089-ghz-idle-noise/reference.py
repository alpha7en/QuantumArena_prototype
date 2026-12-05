from qiskit import QuantumCircuit


def solve():
    qc = QuantumCircuit(8)
    qc.h(0)
    qc.cx(0, 1)
    qc.cx(0, 2)
    qc.cx(1, 3)
    for i in range(4):
        qc.cx(i, i + 4)
    return qc
