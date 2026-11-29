"""Точные проверки против численного сравнения унитарных матриц на малых n."""
import math

import numpy as np
import pytest
from qiskit import QuantumCircuit

from judge2 import exact, sim
from judge2.ir import lower


def same_up_to_phase(A, B):
    ov = np.vdot(A, B)
    if abs(ov) < 1e-9:
        return False
    return np.allclose(B, A * ov / abs(ov), atol=1e-8)


def rand_class(n, kind, rng, depth=30):
    qc = QuantumCircuit(n)
    for _ in range(depth):
        r = rng.random()
        q = int(rng.integers(n))
        a, b = (int(x) for x in rng.choice(n, 2, replace=False)) if n >= 2 else (0, 0)
        if kind == "clifford":
            [lambda: qc.h(q), lambda: qc.s(q), lambda: qc.sdg(q), lambda: qc.x(q), lambda: qc.sx(q),
             lambda: qc.cx(a, b), lambda: qc.cz(a, b), lambda: qc.swap(a, b), lambda: qc.cy(a, b)][int(rng.integers(9))]()
        elif kind == "phasepoly":
            [lambda: qc.t(q), lambda: qc.s(q), lambda: qc.z(q), lambda: qc.x(q), lambda: qc.cx(a, b),
             lambda: qc.cz(a, b), lambda: qc.cp(math.pi / 4, a, b), lambda: qc.swap(a, b),
             lambda: qc.p(math.pi * int(rng.integers(16)) / 8, q),
             lambda: qc.ccz(*[int(x) for x in rng.choice(n, 3, replace=False)]) if n >= 3 else qc.z(q)][
                int(rng.integers(10))]()
        else:  # monomial
            [lambda: qc.x(q), lambda: qc.cx(a, b), lambda: qc.z(q), lambda: qc.t(q), lambda: qc.y(q),
             lambda: qc.ccx(*[int(x) for x in rng.choice(n, 3, replace=False)]) if n >= 3 else qc.x(q),
             lambda: (lambda qs: qc.mcx(qs[:-1], qs[-1]))([int(x) for x in rng.choice(n, n, replace=False)]) if n >= 3 else qc.x(q),
             lambda: qc.rz(rng.uniform(-3, 3), q), lambda: qc.swap(a, b)][int(rng.integers(9))]()
    return qc


def mutate(qc, rng):
    m = qc.copy()
    if len(m.data) and rng.random() < 0.5:
        del m.data[int(rng.integers(len(m.data)))]
    else:
        m.t(int(rng.integers(qc.num_qubits)))
    return m


@pytest.mark.parametrize("kind,fn", [("clifford", exact.clifford_equal), ("phasepoly", exact.phasepoly_equal),
                                     ("monomial", exact.monomial_equal)])
@pytest.mark.parametrize("seed", range(25))
def test_class_checkers(kind, fn, seed):
    rng = np.random.default_rng(seed)
    n = int(rng.integers(2, 6))
    A = rand_class(n, kind, rng)
    # равная схема другой записи: та же схема + пара взаимно обратных гейтов в середине
    B = A.copy()
    B.h(0)
    B.h(0)
    B.cx(0, 1)
    B.cx(0, 1)
    if kind != "clifford":
        B = A.copy()
        B.x(0)
        B.x(0)
    C = mutate(A, rng)
    UA, UB, UC = (sim.unitary(x) for x in (A, B, C))
    pa, pb, pc = (lower(x) for x in (A, B, C))
    assert fn(pa, pb, n, n) is True
    want = same_up_to_phase(UA, UC)
    got = fn(pa, pc, n, n)
    if got is not None:
        assert got == want


def test_large_n_clifford_and_phasepoly():
    n = 400
    A = QuantumCircuit(n)
    A.h(0)
    for i in range(1, n):
        A.cx(i - 1, i)
    B = QuantumCircuit(n)
    B.h(0)
    for i in range(1, n):
        B.cx(0, i)
    assert exact.clifford_equal(lower(A), lower(B), 0, n) is True
    C = B.copy()
    C.z(n - 1)
    C.z(0)
    assert exact.clifford_equal(lower(A), lower(C), 0, n) is True  # Z Z GHZ = GHZ
    C.z(5)
    assert exact.clifford_equal(lower(A), lower(C), 0, n) is False
    # фазовый многочлен: T на чётности через лестницу CX против другой лестницы
    P = QuantumCircuit(n)
    for i in range(n - 1):
        P.cx(i, i + 1)
    P.t(n - 1)
    for i in reversed(range(n - 1)):
        P.cx(i, i + 1)
    Q = QuantumCircuit(n)
    for i in range(n - 1):
        Q.cx(i, n - 1)
    Q.t(n - 1)
    for i in range(n - 1):
        Q.cx(i, n - 1)
    assert exact.phasepoly_equal(lower(P), lower(Q), n, n) is True
    Q2 = Q.copy()
    Q2.t(3)
    assert exact.phasepoly_equal(lower(P), lower(Q2), n, n) is False


def test_ccz_vs_clifford_t_decomposition():
    """CCZ и её разложение в 7 T: фазовые многочлены отличаются тривиальным соотношением mod 2pi."""
    A = QuantumCircuit(3)
    A.ccz(0, 1, 2)
    B = QuantumCircuit(3)
    B.h(2)
    B.ccx(0, 1, 2)
    B.h(2)
    from qiskit import transpile
    C = transpile(B, basis_gates=["cx", "t", "tdg", "h"], optimization_level=0)
    # без H: CCZ = произведение T/Tdg на чётностях (стандартная формула)
    D = QuantumCircuit(3)
    for q in (0, 1, 2):
        D.t(q)
    D.cx(0, 1); D.tdg(1); D.cx(0, 1)
    D.cx(1, 2); D.tdg(2); D.cx(1, 2)
    D.cx(0, 2); D.tdg(2); D.cx(0, 2)
    D.cx(0, 1); D.cx(1, 2); D.t(2); D.cx(1, 2); D.cx(0, 1)
    assert same_up_to_phase(sim.unitary(A), sim.unitary(D))
    assert exact.phasepoly_equal(lower(A), lower(D), 3, 3) is True
    E = D.copy()
    E.t(0)
    assert exact.phasepoly_equal(lower(A), lower(E), 3, 3) is False
    assert exact.phasepoly_equal(lower(A), lower(C), 3, 3) is None  # в C есть H — вне класса


def test_exact_phase_mode():
    A = QuantumCircuit(2)
    A.cz(0, 1)
    B = QuantumCircuit(2)
    B.cz(0, 1)
    B.global_phase = math.pi
    assert exact.phasepoly_equal(lower(A), lower(B), 2, 2, "global") is True
    assert exact.phasepoly_equal(lower(A), lower(B), 2, 2, "exact") is False
    assert exact.monomial_equal(lower(A), lower(B), 2, 2, "exact") is False
    assert exact.monomial_equal(lower(A), lower(B), 2, 2, "global") is True


def test_non_clifford_rotation_is_rejected():
    A = QuantumCircuit(2)
    A.rzz(0.32, 0, 1)
    A.rx(0.48, 0)
    B = QuantumCircuit(2)
    B.rzz(-0.32, 0, 1)
    B.rx(-0.48, 0)
    assert exact.clifford_equal(lower(A), lower(B), 2, 2) is None
    C = QuantumCircuit(2)
    C.rzz(math.pi / 2, 0, 1)
    C.rx(math.pi, 0)
    assert exact.to_tableau_ops(lower(C)) is not None
