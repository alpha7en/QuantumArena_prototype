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


def _bitflip_enc():
    qc = QuantumCircuit(3)
    qc.cx(0, 1)
    qc.cx(0, 2)
    return qc


def bit_flip_code():
    dec = _bitflip_enc()
    dec.ccx(2, 1, 0)
    return {"encode": _bitflip_enc(), "decode": dec}


def no_correction():
    enc = _bitflip_enc()
    enc.h([0, 1, 2])
    dec = QuantumCircuit(3)
    dec.h([0, 1, 2])
    dec.cx(0, 1)
    dec.cx(0, 2)
    return {"encode": enc, "decode": dec}


def missing_final_h():
    enc = _bitflip_enc()
    enc.h([0, 1, 2])
    dec = QuantumCircuit(3)
    dec.h([1, 2])
    dec.cx(0, 1)
    dec.cx(0, 2)
    dec.ccx(2, 1, 0)
    return {"encode": enc, "decode": dec}


WRONG = {
    "код против переворота бита: точность 0.756": bit_flip_code,
    "декодер без исправления: точность 0.9": no_correction,
    "декодер без H на q0": missing_final_h,
}
