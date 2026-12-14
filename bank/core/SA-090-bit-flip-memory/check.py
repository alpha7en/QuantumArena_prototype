from qiskit import QuantumCircuit


def verify(solve, task, kit):
    fns = solve()
    circuits = (fns["encode"], fns["decode"])
    for qc in circuits:
        ok, msg = kit.check_limits(qc, task, {})
        if not ok:
            return False, msg
    noise = task["noise"]
    try:
        # без канала: логический кубит восстановлен (порядок проверок ТЗ: тесты, затем шум)
        ideal = kit.code_fidelity(*circuits, channel=None)
        if ideal < 1 - 1e-6:
            return False, "без ошибок декодер не возвращает исходное состояние на q0"
        value = kit.code_fidelity(*circuits, channel=noise["channel"], model=noise.get("model"))
    except ValueError as error:
        return False, str(error)
    return kit.noise_verdict(value, noise["threshold"], "точность хранения")


def _enc():
    qc = QuantumCircuit(3)
    qc.cx(0, 1)
    qc.cx(0, 2)
    return qc


def no_correction():
    return {"encode": _enc(), "decode": _enc()}


def no_code():
    return {"encode": QuantumCircuit(3), "decode": QuantumCircuit(3)}


def flip_on_decode():
    dec = _enc()
    dec.ccx(2, 1, 0)
    dec.x(0)
    return {"encode": _enc(), "decode": dec}


WRONG = {
    "декодер без исправления: точность 0.9": no_correction,
    "без кодирования: точность 0.9": no_code,
    "декодер переворачивает логический кубит": flip_on_decode,
}
