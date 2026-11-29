from qiskit import QuantumCircuit

from qjudge import exact
from qjudge.scale import adder, ghz


def test_classical_adder_and_mutant():
    a = adder(40)
    r = exact.classical_check(a, a, 81, 82, "global")
    assert r.applicable and r.ok and r.guarantee == "none"   # перенос — многочлен степени ~n
    b = a.copy()
    del b.data[len(b.data) // 2]
    r = exact.classical_check(b, a, 81, 82, "global")
    assert r.applicable and not r.ok


def test_classical_phase_error_detected():
    a = QuantumCircuit(50)
    for i in range(49):
        a.cx(i, i + 1)
    a.t(49)
    b = a.copy()
    b.t(48)
    r = exact.classical_check(a, a, 50, 50, "global")
    assert r.ok and r.guarantee == "probabilistic" and r.eps < 1e-10
    assert not exact.classical_check(b, a, 50, 50, "global").ok
    c = a.copy()
    c.global_phase = 1.0
    c.z(0); c.z(0)
    assert exact.classical_check(c, a, 50, 50, "global").ok


def test_clifford_big():
    g = ghz(300)
    h = QuantumCircuit(300)
    h.h(150)
    for i in range(150, 299):
        h.cx(i, i + 1)
    for i in range(150, 0, -1):
        h.cx(i, i - 1)
    assert exact.clifford_check(h, g, "eq0_phase").ok
    bad = ghz(300)
    bad.z(7)
    assert not exact.clifford_check(bad, g, "eq0_phase").ok
    assert not exact.clifford_check(bad, g, "eq_phase").ok
