"""Датасет для измерения силы тестов: ~1000 экземпляров задач с эталонами, мутантами и верными вариантами.

Экземпляр — задача при фиксированных параметрах: изометрия W (2^d_out x 2^d_in), отношение (фаза global/exact),
эталонная схема и набор других схем с известным ответом:
  * wrong   — неверные решения: мутанты эталона (операторы ниже) и написанные людьми WRONG из банка;
  * correct — эквивалентные записи эталона (транспиляция в другой базис, вставка пар вида H H).
Истина для каждой схемы считается полной проверкой всех 2^d_in базисных входов с общей фазой.

Источники:
  bank/* — все задачи банка с сеткой GRID, каждый набор параметров — отдельный экземпляр;
  12 процедурных семейств с вариациями параметров (см. FAMILIES).
"""
from __future__ import annotations

import importlib.util
import math
import os
import sys
from dataclasses import dataclass, field

import numpy as np
from qiskit import QuantumCircuit, transpile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.join(ROOT, "bank", "core")


@dataclass
class Instance:
    id: str
    family: str
    params: dict
    W: np.ndarray
    d_in: int
    d_out: int
    phase: str  # "global" | "exact"
    ref: QuantumCircuit
    wrong: dict = field(default_factory=dict)    # имя -> схема (кандидат в неверные; истина считается отдельно)
    human: set = field(default_factory=set)      # имена из WRONG банка
    correct: dict = field(default_factory=dict)  # эквивалентные записи эталона


# ---------------------------------------------------------------- мутации схем

ONEQ_SWAP = {"t": "tdg", "tdg": "t", "s": "sdg", "sdg": "s", "h": "x", "x": "h", "z": "s", "y": "x",
             "sx": "h", "sxdg": "sx"}
TWOQ_SWAP = {"cx": "cz", "cz": "cx", "cy": "cx", "ch": "cx", "cp": "crz", "swap": "cx", "rzz": "rxx",
             "crz": "cp"}
OPERATORS = ("del", "repl", "angle_small", "angle_big", "angle_sign", "qubit", "flip", "extra_z", "extra_x",
             "tail", "endian", "phase")


def _rebuild(qc, data):
    out = qc.copy_empty_like()
    for inst in data:
        out.append(inst.operation, inst.qubits, inst.clbits)
    return out


def _gate_insts(qc):
    return [i for i, inst in enumerate(qc.data) if inst.operation.name not in ("barrier", "measure")]


def mutate(qc: QuantumCircuit, op: str, rng) -> QuantumCircuit | None:
    data = list(qc.data)
    idx = _gate_insts(qc)
    n = qc.num_qubits
    if not idx and op not in ("extra_z", "extra_x", "phase"):
        return None
    if op == "del":
        del data[int(rng.choice(idx))]
        return _rebuild(qc, data)
    if op == "repl":
        cand = [i for i in idx if data[i].operation.name in ONEQ_SWAP or data[i].operation.name in TWOQ_SWAP]
        if not cand:
            return None
        i = int(rng.choice(cand))
        inst = data[i]
        name = inst.operation.name
        new = ONEQ_SWAP.get(name) or TWOQ_SWAP.get(name)
        qs = [qc.find_bit(q).index for q in inst.qubits]
        out = _rebuild(qc, data[:i])
        params = list(inst.operation.params)
        g = getattr(out, new)
        try:
            if new in ("cp", "crz", "rxx"):
                g(params[0] if params else math.pi / 2, *qs)
            else:
                g(*qs)
        except Exception:
            return None
        for inst2 in data[i + 1:]:
            out.append(inst2.operation, inst2.qubits, inst2.clbits)
        return out
    if op.startswith("angle"):
        cand = [i for i in idx if inst_params(data[i])]
        if not cand:
            return None
        i = int(rng.choice(cand))
        inst = data[i]
        o = inst.operation.copy()
        th = float(o.params[0])
        if op == "angle_small":
            o.params[0] = th + 1e-3 * (1 if th >= 0 else -1) * max(1.0, abs(th))
        elif op == "angle_big":
            o.params[0] = th + 0.3
        else:
            if abs(th) < 1e-9:
                return None
            o.params[0] = -th
        data[i] = inst.replace(operation=o)
        return _rebuild(qc, data)
    if op == "qubit":
        i = int(rng.choice(idx))
        inst = data[i]
        qs = list(inst.qubits)
        free = [q for q in qc.qubits if q not in qs]
        if not free:
            return None
        qs[int(rng.integers(len(qs)))] = free[int(rng.integers(len(free)))]
        data[i] = inst.replace(qubits=tuple(qs))
        return _rebuild(qc, data)
    if op == "flip":
        cand = [i for i in idx if len(data[i].qubits) == 2]
        if not cand:
            return None
        i = int(rng.choice(cand))
        data[i] = data[i].replace(qubits=tuple(reversed(data[i].qubits)))
        return _rebuild(qc, data)
    if op in ("extra_z", "extra_x"):
        pos = int(rng.integers(len(data) + 1))
        out = _rebuild(qc, data[:pos])
        q = int(rng.integers(n))
        (out.z if op == "extra_z" else out.x)(q)
        for inst2 in data[pos:]:
            out.append(inst2.operation, inst2.qubits, inst2.clbits)
        return out
    if op == "tail":
        k = int(rng.integers(1, 4))
        keep = idx[:-k] if len(idx) > k else []
        cut = set(idx) - set(keep)
        return _rebuild(qc, [d for j, d in enumerate(data) if j not in cut])
    if op == "endian":
        if n < 2:
            return None
        out = QuantumCircuit(n, qc.num_clbits)
        out.global_phase = qc.global_phase
        for inst in data:
            qs = [out.qubits[n - 1 - qc.find_bit(q).index] for q in inst.qubits]
            out.append(inst.operation, qs, [out.clbits[qc.find_bit(c).index] for c in inst.clbits])
        return out
    if op == "phase":
        out = qc.copy()
        out.global_phase += 0.7
        return out
    raise ValueError(op)


def inst_params(inst):
    try:
        return [float(p) for p in inst.operation.params] if inst.operation.params else []
    except (TypeError, ValueError):
        return []


def correct_variants(qc: QuantumCircuit, rng):
    out = {}
    try:
        out["транспиляция rz,sx,cx"] = transpile(qc, basis_gates=["rz", "sx", "x", "cx"], optimization_level=1,
                                                 seed_transpiler=1)
        out["транспиляция u,cz"] = transpile(qc, basis_gates=["u", "cz"], optimization_level=2, seed_transpiler=2)
    except Exception:
        pass
    v = qc.copy()
    q = int(rng.integers(qc.num_qubits))
    v.h(q)
    v.h(q)
    out["вставка H H"] = v
    return out


def add_mutants(inst: Instance, rng, per_op=1):
    for op in OPERATORS:
        for k in range(per_op):
            m = mutate(inst.ref, op, rng)
            if m is not None:
                inst.wrong[f"{op}#{k}"] = m
    inst.correct.update(correct_variants(inst.ref, rng))


# ---------------------------------------------------------------- семейства


def _W_from(ref, d_in, d_out):
    from . import sim
    from .ir import lower
    prog = lower(ref)
    U = sim.run_unitary(prog, sim.basis_columns(prog.n, range(1 << d_in)))
    return U[: 1 << d_out]


def fam_ghz(rng, n):
    qc = QuantumCircuit(n)
    qc.h(0)
    for i in range(1, n):
        qc.cx(i - 1, i) if rng.random() < 0.5 else qc.cx(0, i)
    for q in range(n):
        if rng.random() < 0.3:
            qc.x(q)
    if rng.random() < 0.5:
        qc.z(int(rng.integers(n)))
    return qc, 0, n, "global"


def fam_clifford(rng, n):
    from qiskit.quantum_info import random_clifford
    return random_clifford(n, seed=int(rng.integers(1 << 30))).to_circuit(), n, n, "global"


def fam_clifford_t(rng, n):
    qc = QuantumCircuit(n)
    for _ in range(6 * n):
        r = rng.random()
        q = int(rng.integers(n))
        if r < 0.25:
            qc.h(q)
        elif r < 0.45:
            qc.t(q) if rng.random() < 0.5 else qc.tdg(q)
        elif r < 0.55:
            qc.s(q)
        else:
            a, b = (int(x) for x in rng.choice(n, 2, replace=False))
            qc.cx(a, b)
    return qc, n, n, "global"


def _minterm_ops(qc, n, x, apply):
    flips = [q for q in range(n) if not (x >> q) & 1]
    for q in flips:
        qc.x(q)
    apply()
    for q in flips:
        qc.x(q)


def fam_phase_oracle(rng, n):
    f = rng.random(1 << n) < 0.3
    qc = QuantumCircuit(n)
    for x in np.nonzero(f)[0]:
        _minterm_ops(qc, n, int(x), lambda: qc.mcp(math.pi, list(range(n - 1)), n - 1) if n > 1 else qc.z(0))
    return qc, n, n, "global"


def fam_xor_oracle(rng, n):
    f = rng.random(1 << n) < 0.3
    qc = QuantumCircuit(n + 1)
    for x in np.nonzero(f)[0]:
        _minterm_ops(qc, n, int(x), lambda: qc.mcx(list(range(n)), n))
    return qc, n + 1, n + 1, "exact"


def fam_const_adder(rng, n):
    c = int(rng.integers(1, 1 << n))
    qc = QuantumCircuit(n)
    for k in range(n):  # прибавить 2^k, если бит k константы равен 1: инкремент старших разрядов
        if (c >> k) & 1:
            for t in reversed(range(k, n)):
                ctrls = list(range(k, t))
                if ctrls:
                    qc.mcx(ctrls, t)
                else:
                    qc.x(t)
    return qc, n, n, "global"


def fam_less_than(rng, n):
    c = int(rng.integers(1, 1 << n))
    qc = QuantumCircuit(n)
    for x in range(c):
        _minterm_ops(qc, n, x, lambda: qc.mcp(math.pi, list(range(n - 1)), n - 1) if n > 1 else qc.z(0))
    return qc, n, n, "global"


def fam_qft(rng, n):
    swaps = rng.random() < 0.7
    inv = rng.random() < 0.3
    qc = QuantumCircuit(n)
    for i in reversed(range(n)):
        qc.h(i)
        for j in reversed(range(i)):
            qc.cp(math.pi / 2 ** (i - j), j, i)
    if swaps:
        for i in range(n // 2):
            qc.swap(i, n - 1 - i)
    if inv:
        qc = qc.inverse()
    return qc, n, n, "global"


def fam_trotter(rng, n):
    J, h, t, r = rng.uniform(-1.5, 1.5), rng.uniform(-1.5, 1.5), rng.uniform(0.2, 1.0), int(rng.integers(1, 4))
    qc = QuantumCircuit(n)
    for _ in range(r):
        for i in range(n - 1):
            qc.rzz(2 * J * t / r, i, i + 1)
        for i in range(n):
            qc.rx(2 * h * t / r, i)
    return qc, n, n, "global"


def fam_qaoa(rng, n):
    edges = [(i, j) for i in range(n) for j in range(i + 1, n) if rng.random() < 0.5] or [(0, 1)]
    g, b = rng.uniform(0, math.pi), rng.uniform(0, math.pi)
    qc = QuantumCircuit(n)
    qc.h(range(n))
    for i, j in edges:
        qc.rzz(2 * g, i, j)
    qc.rx(2 * b, range(n))
    return qc, 0, n, "global"


def fam_qubit_perm(rng, n):
    perm = rng.permutation(n)
    qc = QuantumCircuit(n)
    cur = list(range(n))
    for i in range(n):  # сортировка обменами
        j = cur.index(int(perm[i]))
        if j != i:
            qc.swap(i, j)
            cur[i], cur[j] = cur[j], cur[i]
    if qc.size() == 0:
        qc.swap(0, 1)
    return qc, n, n, "global"


def fam_w_like(rng, n):
    """Равная суперпозиция заданного набора базисных строк через последовательные повороты."""
    qc = QuantumCircuit(n)
    qc.x(0)
    for i in range(n - 1):
        th = 2 * math.acos(math.sqrt(1 / (n - i)))
        qc.cry(th, i, i + 1)
        qc.cx(i + 1, i)
    return qc, 0, n, "global"


FAMILIES = {
    "ghz": (fam_ghz, range(2, 10)),
    "clifford": (fam_clifford, range(2, 7)),
    "clifford_t": (fam_clifford_t, range(2, 8)),
    "phase_oracle": (fam_phase_oracle, range(2, 7)),
    "xor_oracle": (fam_xor_oracle, range(2, 6)),
    "const_adder": (fam_const_adder, range(2, 7)),
    "less_than": (fam_less_than, range(2, 7)),
    "qft": (fam_qft, range(2, 8)),
    "trotter": (fam_trotter, range(2, 8)),
    "qaoa": (fam_qaoa, range(3, 9)),
    "qubit_perm": (fam_qubit_perm, range(3, 9)),
    "w_like": (fam_w_like, range(3, 9)),
}


# ---------------------------------------------------------------- банк


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def bank_instances(rng, per_op=1):
    import yaml
    sys.path.insert(0, os.path.join(ROOT, "bank", "tools"))
    from . import kit
    sys.modules.setdefault("sakit", kit)
    out = []
    for d in sorted(os.listdir(CORE)):
        p = os.path.join(CORE, d)
        if not os.path.isdir(p):
            continue
        chk = _load(os.path.join(p, "check.py"), f"check_{d}")
        if not hasattr(chk, "GRID"):
            continue
        task = yaml.safe_load(open(os.path.join(p, "task.yaml"), encoding="utf-8"))
        rel = task["facets"]["check"]
        if rel == "score":
            rel = task["scoring"]["relation"]
        ref = _load(os.path.join(p, "reference.py"), f"ref_{d}")
        for k, params in enumerate(chk.GRID):
            W, d_in, d_out = chk.spec(**params)
            qc = ref.solve(**params)
            if qc.num_qubits > 12:
                continue
            inst = Instance(f"{d}#{k}", "bank", dict(params), np.asarray(W, dtype=complex), d_in, d_out,
                            kit.RELATIONS[rel], qc)
            for name, fn in getattr(chk, "WRONG", {}).items():
                try:
                    inst.wrong["human:" + name] = fn(**params)
                    inst.human.add("human:" + name)
                except Exception:
                    pass
            add_mutants(inst, rng, per_op)
            out.append(inst)
    return out


def build(target=1000, seed=0, per_op=1):
    rng = np.random.default_rng(seed)
    insts = bank_instances(rng, per_op)
    fams = list(FAMILIES)
    need = max(0, target - len(insts))
    per_fam = math.ceil(need / len(fams))
    for fam in fams:
        fn, ns = FAMILIES[fam]
        ns = list(ns)
        for k in range(per_fam):
            n = ns[k % len(ns)]
            qc, d_in, d_out, phase = fn(rng, n)
            W = _W_from(qc, d_in, d_out)
            inst = Instance(f"{fam}#{k}", fam, {"n": n}, W, d_in, d_out, phase, qc)
            add_mutants(inst, rng, per_op)
            insts.append(inst)
    return insts
