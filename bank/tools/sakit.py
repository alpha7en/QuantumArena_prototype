"""sakit — набор проверок банка задач sparq arena.

Это НЕ боевая тестирующая система, а её заглушка для авторов задач: численная проверка на малых размерах
(вектор состояния и матрица, до ~12 кубитов). Интерфейс повторяет то, что должна уметь боевая система:
отношения эквивалентности из статьи о ladder_ec (eq, eq_phase, eq0, eq0_phase, eq_anc, eq_anc_phase)
и «особые» режимы (распределение измерений, чёрный ящик, динамические схемы, числовой ответ).

Соглашения банка (совпадают с data/own_generators/common.py репозитория ladder_ec):
  * порядок кубитов как в Qiskit: кубит i — это бит i целого числа (little-endian);
  * рабочие кубиты идут первыми, вспомогательные — последними;
  * спецификация задачи — изометрия W формы (2^d_out, 2^d_in): вход на кубитах 0..d_in-1, остальные
    стартуют в |0>; выход на кубитах 0..d_out-1, остальные обязаны вернуться в |0>.
"""
from __future__ import annotations

import math

import numpy as np
from qiskit import QuantumCircuit
from qiskit.quantum_info import Operator

ATOL = 1e-6
IGNORED = {"barrier"}
NON_GATES = {"barrier", "measure", "reset", "if_else"}

# ---------------------------------------------------------------- спецификации


def state(vec):
    """Спецификация «состояние из |0...0>»: возвращает (W, 0, n)."""
    v = np.asarray(vec, dtype=complex).reshape(-1)
    v = v / np.linalg.norm(v)
    return v.reshape(-1, 1), 0, int(round(math.log2(v.size)))


def ket(n, amps):
    """Вектор на n кубитах по словарю {индекс или битовая строка 'q_{n-1}...q_0': амплитуда}."""
    v = np.zeros(2 ** n, dtype=complex)
    for k, a in amps.items():
        v[int(k, 2) if isinstance(k, str) else k] = a
    return v


def op(U):
    """Спецификация «преобразование на d кубитах»: (U, d, d)."""
    U = np.asarray(U, dtype=complex)
    d = int(round(math.log2(U.shape[0])))
    return U, d, d


def perm(d, f):
    """Матрица перестановки базисных состояний |x> -> |f(x)> на d кубитах."""
    U = np.zeros((2 ** d, 2 ** d), dtype=complex)
    for x in range(2 ** d):
        U[f(x), x] = 1
    return U


def xor_oracle(n, f):
    """|x>|y> -> |x>|y xor f(x)>: x на кубитах 0..n-1, y — кубит n."""
    return perm(n + 1, lambda v: v ^ (f(v & (2 ** n - 1)) << n))


def phase_oracle(n, f):
    """|x> -> (-1)^f(x) |x> на n кубитах."""
    return np.diag([(-1.0) ** f(x) for x in range(2 ** n)]).astype(complex)


def kron(*ms):
    """Тензорное произведение в порядке Qiskit: kron(A_на_кубите_0, B_на_кубите_1, ...)."""
    out = np.array([[1]], dtype=complex)
    for m in ms:
        out = np.kron(np.asarray(m, dtype=complex), out)
    return out


I2 = np.eye(2, dtype=complex)
X = np.array([[0, 1], [1, 0]], dtype=complex)
Y = np.array([[0, -1j], [1j, 0]], dtype=complex)
Z = np.diag([1, -1]).astype(complex)
H = np.array([[1, 1], [1, -1]], dtype=complex) / math.sqrt(2)
PAULI = {"I": I2, "X": X, "Y": Y, "Z": Z}


def bits(x, n):
    """Список битов числа x: bits(x, n)[i] — бит i."""
    return [(x >> i) & 1 for i in range(n)]


# ---------------------------------------------------------------- симуляция


def unitary(qc: QuantumCircuit) -> np.ndarray:
    return Operator(qc).data


def check_isometry(qc, W, d_in, d_out, phase="global"):
    """Сравнить схему со спецификацией-изометрией. phase: 'global' (с точностью до фазы) или 'exact'."""
    N = qc.num_qubits
    if N < max(d_in, d_out):
        return False, f"в схеме {N} кубитов, нужно не меньше {max(d_in, d_out)}"
    if N <= 10:
        V = unitary(qc)[:, : 2 ** d_in]
    else:  # большие схемы: по одному столбцу через вектор состояния
        from qiskit.quantum_info import Statevector
        V = np.zeros((2 ** N, 2 ** d_in), dtype=complex)
        for x in range(2 ** d_in):
            e = np.zeros(2 ** N, dtype=complex)
            e[x] = 1
            V[:, x] = Statevector(e).evolve(qc).data
    top, rest = V[: 2 ** d_out, :], V[2 ** d_out:, :]
    if np.linalg.norm(rest) > 1e-5:
        return False, "вспомогательные кубиты не вернулись в |0>"
    W = np.asarray(W, dtype=complex)
    if phase == "exact":
        ok = np.allclose(top, W, atol=1e-5)
        return ok, "" if ok else "матрица отличается от целевой (фаза учитывается)"
    ov = np.vdot(W, top)
    norm = np.linalg.norm(W) ** 2
    ok = abs(abs(ov) - norm) < 1e-5 * norm
    return ok, "" if ok else "результат отличается от целевого"


RELATIONS = {
    "eq": "exact", "eq_phase": "global",
    "eq0": "exact", "eq0_phase": "global",
    "eq_anc": "exact", "eq_anc_phase": "global",
}


def apply_matrix(psi, mat, qubits, N):
    """Применить матрицу (little-endian по списку qubits) к вектору состояния на N кубитах."""
    k = len(qubits)
    t = psi.reshape([2] * N)
    in_axes = [N - 1 - qubits[k - 1 - a] for a in range(k)]
    m = np.asarray(mat, dtype=complex).reshape([2] * (2 * k))
    t = np.tensordot(m, t, axes=(list(range(k, 2 * k)), in_axes))
    t = np.moveaxis(t, list(range(k)), in_axes)
    return t.reshape(-1)


def _project(psi, q, bit, N):
    idx = np.arange(psi.size)
    mask = ((idx >> q) & 1) == bit
    out = np.where(mask, psi, 0)
    p = float(np.vdot(out, out).real)
    return p, (out / math.sqrt(p) if p > 1e-12 else out)


def run_dynamic(qc: QuantumCircuit, psi0=None):
    """Перебор ветвей схемы с измерениями, reset и if_test.

    Возвращает список ветвей (вероятность, вектор состояния, кортеж классических битов).
    """
    N, C = qc.num_qubits, qc.num_clbits
    if psi0 is None:
        psi0 = np.zeros(2 ** N, dtype=complex)
        psi0[0] = 1
    branches = [(1.0, np.asarray(psi0, dtype=complex), (0,) * C)]

    def run(circ, qmap, cmap, branches):
        for inst in circ.data:
            name = inst.operation.name
            qs = [qmap[circ.find_bit(q).index] for q in inst.qubits]
            cs = [cmap[circ.find_bit(c).index] for c in inst.clbits]
            if name in IGNORED:
                continue
            new = []
            if name == "measure":
                for p, psi, cl in branches:
                    for b in (0, 1):
                        pb, out = _project(psi, qs[0], b, N)
                        if pb > 1e-12:
                            c2 = list(cl)
                            c2[cs[0]] = b
                            new.append((p * pb, out, tuple(c2)))
            elif name == "reset":
                for p, psi, cl in branches:
                    for b in (0, 1):
                        pb, out = _project(psi, qs[0], b, N)
                        if pb > 1e-12:
                            if b:
                                out = apply_matrix(out, X, [qs[0]], N)
                            new.append((p * pb, out, cl))
            elif name == "if_else":
                target, value = inst.operation.condition
                blocks = inst.operation.blocks
                for p, psi, cl in branches:
                    if hasattr(target, "__len__"):
                        got = sum(cl[cmap[circ.find_bit(c).index]] << i for i, c in enumerate(target))
                    else:
                        got = cl[cmap[circ.find_bit(target).index]]
                    block = blocks[0] if got == int(value) else (blocks[1] if len(blocks) > 1 else None)
                    if block is None:
                        new.append((p, psi, cl))
                    else:
                        new.extend(run(block, qs, cs, [(p, psi, cl)]))
            else:
                mat = Operator(inst.operation).data
                for p, psi, cl in branches:
                    new.append((p, apply_matrix(psi, mat, qs, N), cl))
            branches = new
        return branches

    return run(qc, list(range(N)), list(range(C)), branches)


def distribution(qc, psi0=None):
    """Распределение классических битов в конце схемы: {'c_{C-1}...c_0': вероятность}."""
    out = {}
    for p, _, cl in run_dynamic(qc, psi0):
        key = "".join(str(b) for b in reversed(cl))
        out[key] = out.get(key, 0.0) + p
    return out


def reduced_fidelity(psi, qubits, target, N):
    """<target| rho_qubits |target> для чистого состояния psi на N кубитах."""
    t = psi.reshape([2] * N)
    keep = [N - 1 - q for q in reversed(qubits)]
    rest = [a for a in range(N) if a not in keep]
    t = np.transpose(t, keep + rest).reshape(2 ** len(qubits), -1)
    rho = t @ t.conj().T
    v = np.asarray(target, dtype=complex).reshape(-1)
    return float(np.real(np.vdot(v, rho @ v)))


def random_state(d, rng):
    v = rng.normal(size=2 ** d) + 1j * rng.normal(size=2 ** d)
    return v / np.linalg.norm(v)


def embed(vec, d, N):
    """Вектор на кубитах 0..d-1, остальные N-d кубитов в |0>."""
    out = np.zeros(2 ** N, dtype=complex)
    out[: 2 ** d] = vec
    return out


def as_gate(U_or_qc, name="oracle"):
    """Чёрный ящик для задач на алгоритмы: гейт с именем `oracle` (считается лимитом oracle_calls)."""
    if isinstance(U_or_qc, QuantumCircuit):
        g = U_or_qc.to_gate()
    else:
        from qiskit.circuit.library import UnitaryGate
        g = UnitaryGate(np.asarray(U_or_qc, dtype=complex))
    g.name = name
    return g


# ---------------------------------------------------------------- ресурсы и ограничения

ALIASES = {
    "mcx": {"cx", "ccx", "mcx", "c3x", "c4x", "mcx_gray", "mcx_vchain", "mcx_recursive"},
    "mcp": {"cp", "mcphase"},
    "mcz": {"cz", "ccz", "mcz"},
}


def metrics(qc: QuantumCircuit) -> dict:
    ops = []

    def walk(circ, qmap):
        for inst in circ.data:
            name = inst.operation.name
            qs = [qmap[circ.find_bit(q).index] for q in inst.qubits]
            if name == "if_else":
                for b in inst.operation.blocks:
                    if b is not None:
                        walk(b, qs)
                continue
            ops.append((name, qs))

    walk(qc, list(range(qc.num_qubits)))
    gates = [(n, q) for n, q in ops if n not in NON_GATES]
    return {
        "qubits": qc.num_qubits,
        "gates": len(gates),
        "depth": qc.depth(lambda i: i.operation.name not in IGNORED),
        "two_qubit": sum(1 for n, q in gates if len(q) >= 2 and n != "oracle"),
        "cx": sum(1 for n, _ in gates if n == "cx"),
        "t": sum(1 for n, _ in gates if n in ("t", "tdg")),
        "oracle_calls": sum(1 for n, _ in gates if n.startswith("oracle")),
        "measurements": sum(1 for n, _ in ops if n == "measure"),
        "names": sorted({n for n, _ in ops}),
        "ops": ops,
    }


def _allowed(basis):
    out = set()
    for g in basis:
        out |= ALIASES.get(g, {g})
    return out | {"barrier"}


def coupling_ok(a, b, kind, n, edges=None):
    if kind == "all":
        return True
    if kind == "line":
        return abs(a - b) == 1
    if kind == "ring":
        return abs(a - b) in (1, n - 1)
    if kind == "star":
        return 0 in (a, b)
    if kind == "custom":
        return (a, b) in edges or (b, a) in edges
    raise ValueError(kind)


def evaluate(expr, params):
    """Лимит задачи: число или выражение от параметров, например 'ceil(n/2)+1'."""
    if isinstance(expr, (int, float)):
        return expr
    env = {"ceil": math.ceil, "floor": math.floor, "log2": math.log2, "max": max, "min": min, "pi": math.pi}
    env.update({k: v for k, v in params.items() if isinstance(v, (int, float))})
    return eval(expr, {"__builtins__": {}}, env)  # noqa: S307 — выражения пишет автор задачи, не участник


def check_limits(qc, task, params):
    """Дешёвые проверки каскада: число кубитов, базис, связность, бюджеты. Возвращает (ok, сообщение)."""
    m = metrics(qc)
    f = task["facets"]
    q = task.get("qubits")
    if q is not None:
        cap = evaluate(q["data"], params) + evaluate(q.get("ancilla_max", 0), params)
        if m["qubits"] > cap:
            return False, f"число кубитов: {m['qubits']} из {cap}"
    g = f["gates"]
    if g["mode"] != "free":
        allowed = _allowed(g["set"]) | {"oracle"}
        if f.get("measure", "none") != "none":
            allowed |= {"measure", "if_else", "reset"} if f["measure"] == "mid" else {"measure"}
        bad = [n for n in m["names"] if n not in allowed and not n.startswith("oracle")]
        if bad:
            return False, f"гейт вне базиса: {bad[0]}"
    elif f.get("measure", "none") == "none" and (m["measurements"] or "reset" in m["names"]):
        return False, "измерения в этой задаче не разрешены"
    kind = f.get("coupling", "all")
    if kind != "all":
        edges = [tuple(e) for e in f.get("edges", [])]
        for name, qs in m["ops"]:
            if name in NON_GATES or len(qs) < 2:
                continue
            if len(qs) > 2 or not coupling_ok(qs[0], qs[1], kind, m["qubits"], edges):
                return False, f"нарушена связность: {name} на кубитах {qs}"
    for key, expr in (task.get("limits") or {}).items():
        if key in ("time_ms", "memory_mb"):
            continue
        cap = evaluate(expr, params)
        if m[key] > cap:
            return False, f"превышен лимит {key}: {m[key]} из {cap}"
    return True, ""


# ---------------------------------------------------------------- шум (ярус L6, W4-NOISE)
#
# Точная симуляция матрицы плотности: никакой выборки, вердикт детерминирован и не зависит от удачи.
# Модель шума — словарь из карточки задачи (поле noise.model):
#   p1        — деполяризующий канал после каждого однокубитного гейта;
#   p2        — двухкубитный деполяризующий канал после каждого двухкубитного гейта;
#   p2_edges  — {"a-b": p} — своя вероятность для пары кубитов (неоднородное железо);
#   p_idle    — дефазировка (Z с вероятностью p) на каждом простаивающем кубите в каждом слое.
# Слои строятся жадно (ASAP), как в metrics()["depth"]. Гейты на трёх и более кубитах запрещены:
# на железе их всё равно раскладывают, а модель шума должна видеть каждую двухкубитную операцию.

NOISE_MAX_QUBITS = 8
NOISE_TOL = 1e-9


def _pauli_kraus(k, weights):
    """Каналы Паули на k кубитах: weights — {метка Паули: вероятность}, остаток — на I."""
    from qiskit.quantum_info import Kraus, Pauli

    total = sum(float(p) for p in weights.values())
    if any(float(p) < 0 for p in weights.values()) or total > 1.0 + 1e-12:
        raise ValueError(f"канал Паули: вероятности должны быть неотрицательны и в сумме не больше 1, сейчас {total:g}")
    rest = 1.0 - total
    ops = [math.sqrt(max(rest, 0.0)) * np.eye(2 ** k)]
    ops += [math.sqrt(p) * Pauli(label).to_matrix() for label, p in weights.items() if p > 0]
    return Kraus(ops)


def depolarizing(k, p):
    """(1-p)·ρ + p·I/2^k ⊗ Tr ρ, записанный через 4^k операторов Паули."""
    from itertools import product

    labels = ["".join(s) for s in product("IXYZ", repeat=k)][1:]
    return _pauli_kraus(k, {label: p / 4 ** k for label in labels})


def _noise_p(model, qs):
    if len(qs) > 2:
        return 0.0  # только в бесшумной модели, см. noisy_layers
    if len(qs) == 1:
        return float(model.get("p1", 0.0))
    a, b = sorted(qs)
    edges = _edge_table(model)
    return float(edges.get((a, b), model.get("p2", 0.0)))


def _edge_table(model):
    """p2_edges с ключами «a-b» в любом порядке → {(min, max): p}; дубликат пары с разными p — ошибка."""
    out = {}
    for key, p in (model.get("p2_edges") or {}).items():
        a, b = (int(x) for x in str(key).split("-"))
        pair = (min(a, b), max(a, b))
        if pair in out and out[pair] != float(p):
            raise ValueError(f"p2_edges: пара {pair[0]}-{pair[1]} задана дважды с разной вероятностью")
        out[pair] = float(p)
    return out


def _is_library_gate(op):
    """Гейт стандартной библиотеки Qiskit с тем же именем, а не свой гейт, названный «cx» или «h»."""
    from qiskit.circuit.library import get_standard_gate_name_mapping

    ref = get_standard_gate_name_mapping().get(op.name)
    if ref is None or getattr(ref, "num_qubits", None) != op.num_qubits:
        return False
    return getattr(op, "base_class", type(op)) is getattr(ref, "base_class", type(ref))


def noisy_layers(qc, allow_multi=False):
    """Жадные слои: [(operation, кубиты)] по слоям. Барьеры пропускаются.

    Гейты на трёх и более кубитах допустимы только в бесшумной модели (allow_multi): там шум задаёт
    само условие задачи (канал между кодером и декодером), а не гейты участника.
    """
    times, layers = {}, []
    for inst in qc.data:
        name = inst.operation.name
        if name in IGNORED:
            continue
        qs = [qc.find_bit(q).index for q in inst.qubits]
        if name in NON_GATES or name == "delay" or inst.clbits:
            raise ValueError(f"инструкция {name} запрещена: модель ошибок описывает только гейты")
        if len(qs) > 2 and not allow_multi:
            raise ValueError(f"гейт {name} на {len(qs)} кубитах запрещён: разложите его на одно- и двухкубитные")
        if not allow_multi and not _is_library_gate(inst.operation):
            # шум начисляется на каждую инструкцию: свой гейт (oracle, unitary, «cx» со своим определением)
            # спрятал бы под один шаг шума целую подсхему
            raise ValueError(
                f"гейт {name} запрещён в задаче с шумом: используйте гейты стандартной библиотеки Qiskit"
            )
        t = max((times.get(q, 0) for q in qs), default=0)
        for q in qs:
            times[q] = t + 1
        while len(layers) <= t:
            layers.append([])
        layers[t].append((inst.operation, qs))
    return layers


def noisy_run(qc, model, rho0=None, offset=0, total=None):
    """Матрица плотности после схемы qc с шумом model.

    Схема действует на кубиты offset..offset+qc.num_qubits-1 регистра из total кубитов (остальные —
    бесшумные эталонные кубиты для точности процесса). Начальное состояние rho0 по умолчанию |0…0>.
    """
    from qiskit.quantum_info import DensityMatrix, Operator as _Op

    n = qc.num_qubits
    total = total if total is not None else n + offset
    if total > NOISE_MAX_QUBITS:
        raise ValueError(f"число кубитов: {total} из {NOISE_MAX_QUBITS} для точной симуляции матрицы плотности")
    rho = rho0 if rho0 is not None else DensityMatrix.from_label("0" * total)
    p_idle = float(model.get("p_idle", 0.0))
    dephase = _pauli_kraus(1, {"Z": p_idle}) if p_idle > 0 else None
    noiseless = not any(float(model.get(key, 0.0)) for key in ("p1", "p2", "p_idle")) and not any(
        float(v) for v in (model.get("p2_edges") or {}).values()
    )
    for layer in noisy_layers(qc, allow_multi=noiseless):
        touched = set()
        for op, qs in layer:
            args = [q + offset for q in qs]
            rho = rho.evolve(_Op(op), qargs=args)
            p = _noise_p(model, qs)
            if p > 0:
                rho = rho.evolve(depolarizing(len(qs), p), qargs=args)
            touched.update(qs)
        if dephase is not None:
            for q in range(n):
                if q not in touched:
                    rho = rho.evolve(dephase, qargs=[q + offset])
    return rho


def pauli_channel(rho, qubits, weights):
    """Шум из условия задачи: независимый канал Паули на каждом из qubits."""
    ch = _pauli_kraus(1, weights)
    for q in qubits:
        rho = rho.evolve(ch, qargs=[q])
    return rho


def fidelity_to_state(rho, psi):
    """⟨ψ|ρ|ψ⟩ для чистой цели ψ."""
    psi = np.asarray(psi, dtype=complex)
    return float(np.real(np.vdot(psi, np.asarray(rho.data) @ psi)))


def bell_pairs(k):
    """Максимально запутанное состояние k эталонных кубитов (0..k-1) с k кубитами системы (k..2k-1)."""
    from qiskit.quantum_info import DensityMatrix

    qc = QuantumCircuit(2 * k)
    for i in range(k):
        qc.h(i)
        qc.cx(i, k + i)
    return DensityMatrix(qc)


def choi_vector(U):
    """Чистое состояние (I ⊗ U)|Φ⟩ в том же порядке кубитов, что bell_pairs."""
    U = np.asarray(U, dtype=complex)
    d = U.shape[0]
    k = int(round(math.log2(d)))
    phi = np.zeros(d * d, dtype=complex)
    for i in range(d):
        phi[i + d * i] = 1.0  # эталон — младшие биты, система — старшие
    phi /= math.sqrt(d)
    return np.kron(U, np.eye(d)) @ phi


def process_fidelity(qc, U, model):
    """Точность процесса F_e = ⟨Φ_U|ρ|Φ_U⟩ шумной реализации qc относительно унитарной U."""
    k = qc.num_qubits
    rho = noisy_run(qc, model, rho0=bell_pairs(k), offset=k, total=2 * k)
    return fidelity_to_state(rho, choi_vector(U))


def code_fidelity(encode, decode, channel, model=None):
    """Точность хранения логического кубита: кодер, канал Паули из условия на всех кубитах, декодер.

    Логический кубит — кубит 0 схем; он запутан с бесшумным эталонным кубитом, поэтому проверяются сразу
    все входные состояния. Анциллы после декодера могут остаться в любом состоянии.
    """
    from qiskit.quantum_info import DensityMatrix, partial_trace

    n = encode.num_qubits
    if decode.num_qubits != n:
        raise ValueError(f"число кубитов: у кодера {n}, у декодера {decode.num_qubits}")
    model = model or {}
    pre = QuantumCircuit(n + 1)
    pre.h(0)
    pre.cx(0, 1)
    rho = noisy_run(encode, model, rho0=DensityMatrix(pre), offset=1, total=n + 1)
    if channel:
        rho = pauli_channel(rho, list(range(1, n + 1)), channel)
    rho = noisy_run(decode, model, rho0=rho, offset=1, total=n + 1)
    kept = partial_trace(rho, list(range(2, n + 1))) if n > 1 else rho
    bell = np.array([1, 0, 0, 1], dtype=complex) / math.sqrt(2)
    return fidelity_to_state(kept, bell)


def noise_verdict(value, threshold, what="точность"):
    """Сообщение для вердикта NZ (каскад судьи узнаёт его по слову «шум»)."""
    if value + NOISE_TOL >= threshold:
        return True, ""
    return False, f"не выдержал шум: {what} {value:.6f} ниже порога {threshold:.6f} (на {threshold - value:.2e})"
