from qiskit import QuantumCircuit


def solve():
    encode = QuantumCircuit(3)
    encode.cx(0, 1)
    encode.cx(0, 2)
    encode.h([0, 1, 2])
    decode = QuantumCircuit(3)
    decode.h([0, 1, 2])
    decode.cx(0, 1)
    decode.cx(0, 2)
    decode.ccx(2, 1, 0)
    return {"encode": encode, "decode": decode}
