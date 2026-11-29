"""Тестовые входы («шоты») для проверки схемы при фиксированных параметрах.

Проверка на наборе входов S (столбцы, 2^d_in x K): выходы схемы V S сравниваются с W S поточечно с одной общей
фазой на весь набор; вспомогательные кубиты обязаны вернуться в |0>.

Стратегии:
  full      — все 2^d_in базисных входа (полная проверка; ею же считается истина);
  randK     — K случайных плотных состояний (мера Хаара);
  basisK    — K случайных базисных состояний;
  struct    — эвристика без обучения: края (0, все единицы, чередование), одиночные биты, |+>^n, одно случайное;
  targeted  — алгоритм ниже.

Алгоритм targeted (офлайн, при подготовке задачи):
  1. Пул кандидатов: базисные состояния (все или структурные и случайные), пары (|a> + e^{i phi}|b>)/sqrt2,
     произведения случайных однокубитных состояний, несколько плотных.
  2. Обучающие мутанты эталона (удаление и замена гейтов, углы, кубиты, хвост без развычисления, порядок
     кубитов...). Для каждого мутанта и каждого кандидата — запас: максимальное отклонение амплитуды.
  3. Жадное покрытие: берём вход, который ловит больше всего ещё не пойманных мутантов с запасом > tau.
  4. «Обратный прогон» для мутантов, которых не ловит ни один кандидат: степенной метод для A^dagger A,
     A = V - e^{i phi} W; A применяется прямым прогоном мутанта, A^dagger — прогоном обратной схемы
     (гейты в обратном порядке, сопряжённые). Получаем вход, на котором ошибка мутанта максимальна.
  5. В конец всегда добавляется одно плотное случайное состояние: оно связывает фазы всех входов и страхует
     от ошибок, которых не было среди мутантов.
"""
from __future__ import annotations

import math

import numpy as np

from . import sim
from .ir import lower

TOL = 1e-5


def outputs(prog, S):
    return sim.apply_to_inputs(prog, S)


def verdict(prog, W, S, d_out, phase, tol=TOL):
    """(ok, отклонение) для схемы prog на входах S."""
    if prog.n < max(d_out, int(round(math.log2(S.shape[0])))):
        return False, math.inf
    out = outputs(prog, S)
    top, rest = out[: 1 << d_out], out[1 << d_out:]
    if rest.size and np.abs(rest).max() > tol:
        return False, float(np.abs(rest).max())
    E = W @ S
    if phase == "exact":
        dev = float(np.abs(top - E).max())
    else:
        ov = np.vdot(E, top)
        if abs(ov) < 1e-12:
            return False, 1.0
        dev = float(np.abs(top - (ov / abs(ov)) * E).max())
    return dev <= tol, dev


def per_shot_margin(top, rest, E, phase):
    """Отклонение по каждому входу отдельно (фаза — своя на вход): нижняя оценка силы набора."""
    m = np.abs(rest).max(axis=0) if rest.size else np.zeros(top.shape[1])
    if phase == "exact":
        return np.maximum(m, np.abs(top - E).max(axis=0))
    ov = np.einsum("ij,ij->j", E.conj(), top)
    ph = np.where(np.abs(ov) > 1e-12, ov / np.maximum(np.abs(ov), 1e-300), 1.0)
    return np.maximum(m, np.abs(top - ph[None, :] * E).max(axis=0))


# ---------------------------------------------------------------- входы


def haar(d, k, rng):
    v = rng.normal(size=(1 << d, k)) + 1j * rng.normal(size=(1 << d, k))
    return v / np.linalg.norm(v, axis=0)


def basis(d, xs):
    S = np.zeros((1 << d, len(xs)), dtype=complex)
    S[np.asarray(xs, dtype=np.int64), np.arange(len(xs))] = 1
    return S


def structured_basis(d):
    full = (1 << d) - 1
    xs = {0, full, int("01" * d, 2) & full, int("10" * d, 2) & full, 1, 1 << (d - 1) if d else 0}
    for q in range(d):
        xs.add(1 << q)
        xs.add(full ^ (1 << q))
    return sorted(xs)


def product_states(d, k, rng):
    out = np.ones((1, k), dtype=complex)
    for _ in range(d):
        th, ph = rng.uniform(0, math.pi, k), rng.uniform(0, 2 * math.pi, k)
        q = np.stack([np.cos(th / 2), np.exp(1j * ph) * np.sin(th / 2)])
        out = np.einsum("ak,bk->bak", out, q).reshape(-1, k)
    return out


def plus_state(d):
    return np.full((1 << d, 1), 1 / math.sqrt(1 << d), dtype=complex)


def pool(d, rng, max_basis=64):
    cols = []
    if (1 << d) <= max_basis:
        cols.append(basis(d, range(1 << d)))
        xs = list(range(1 << d))
    else:
        xs = sorted(set(structured_basis(d)) | set(int(x) for x in rng.integers(0, 1 << d, max_basis)))
        cols.append(basis(d, xs))
    if d >= 1:
        pairs = []
        for _ in range(min(24, len(xs) * (len(xs) - 1) // 2)):
            a, b = rng.choice(xs, 2, replace=False)
            v = np.zeros(1 << d, dtype=complex)
            v[a] = 1 / math.sqrt(2)
            v[b] = np.exp(1j * rng.choice([0, math.pi / 2])) / math.sqrt(2)
            pairs.append(v)
        if pairs:
            cols.append(np.stack(pairs, axis=1))
    cols.append(product_states(d, 8, rng))
    cols.append(plus_state(d))
    cols.append(haar(d, 4, rng))
    return np.concatenate(cols, axis=1)


# ---------------------------------------------------------------- стратегии


def strategy_inputs(name, inst, rng, k=None):
    d = inst.d_in
    if d == 0:  # приготовление состояния: единственный вход |0...0>
        return np.ones((1, 1), dtype=complex)
    if name == "full":
        return basis(d, range(1 << d))
    if name.startswith("rand"):
        return haar(d, int(name[4:]), rng)
    if name.startswith("basis"):
        K = min(int(name[5:]), 1 << d)
        return basis(d, rng.choice(1 << d, K, replace=False))
    if name == "struct":
        xs = structured_basis(d)
        return np.concatenate([basis(d, xs), plus_state(d), haar(d, 1, rng)], axis=1)
    raise ValueError(name)


def ground_truth(prog, inst):
    return verdict(prog, inst.W, basis(inst.d_in, range(1 << inst.d_in)), inst.d_out, inst.phase)[0]


def adjoint_program(qc):
    return lower(qc.inverse())


def backward_refine(qc_mut, inst, rng, iters=10):
    """Вход, на котором мутант сильнее всего отличается от эталона: степенной метод для A^dagger A."""
    d, N = inst.d_in, qc_mut.num_qubits
    fwd = lower(qc_mut)
    try:
        bwd = adjoint_program(qc_mut)
    except Exception:
        return None
    s = haar(d, 1, rng)
    Wfull = np.zeros((1 << N, 1 << d), dtype=complex)
    Wfull[: inst.W.shape[0]] = inst.W
    for _ in range(iters):
        vs = outputs(fwd, s)
        ws = Wfull @ s
        ov = np.vdot(ws, vs)
        ph = ov / abs(ov) if abs(ov) > 1e-12 and inst.phase != "exact" else 1.0
        r = vs - ph * ws  # A s
        # A^dagger r = V^dagger r - conj(ph) W^dagger r; V^dagger — прогон обратной схемы
        psi = r.copy()
        sim.run_unitary(bwd, psi)
        g = psi[: 1 << d] - np.conj(ph) * (Wfull.conj().T @ r)
        nrm = np.linalg.norm(g)
        if nrm < 1e-14:
            break
        s = g / nrm
    return s


def targeted(inst, train_mutants, rng, tau=1e-3, kmax=12):
    """Набор входов для экземпляра по обучающим мутантам (схемы, заведомо неверные)."""
    d = inst.d_in
    if d == 0:
        return np.ones((1, 1), dtype=complex)
    P = pool(d, rng)
    E = inst.W @ P
    margins = []
    for qc in train_mutants:
        prog = lower(qc)
        if prog.n < inst.d_out:
            continue
        out = outputs(prog, P)
        margins.append(per_shot_margin(out[: 1 << inst.d_out], out[1 << inst.d_out:], E, inst.phase))
    chosen = []
    if margins:
        M = np.stack(margins)  # мутанты x кандидаты
        caught = M > tau
        alive = np.ones(M.shape[0], dtype=bool)
        while alive.any() and len(chosen) < kmax:
            gain = caught[alive].sum(axis=0)
            if gain.max() == 0:
                break
            score = gain + 1e-3 * np.log10(np.maximum(M[alive], 1e-16)).mean(axis=0)
            j = int(np.argmax(score))
            chosen.append(j)
            alive &= ~caught[:, j]
        hard = [train_mutants[i] for i in np.nonzero(alive)[0]] if alive.any() else []
    else:
        hard = []
    cols = [P[:, chosen]] if chosen else []
    for qc in hard[:3]:
        s = backward_refine(qc, inst, rng)
        if s is not None:
            cols.append(s)
    act = activation_inputs(inst.ref, d, rng)
    if act.shape[1]:
        cols.append(act)
    cols.append(haar(d, 1, rng))
    return np.concatenate(cols, axis=1)


# ---------------------------------------------------------------- входы-активаторы («обратный прогон» эталона)


def activation_inputs(ref_qc, d_in, rng, per_gate=1, min_k=2, limit=32):
    """Для каждого многократно управляемого гейта эталона — вход, на котором этот гейт срабатывает.

    Узкое место схемы — гейт, который действует только на малой доле входов (MCX, MCZ, MCP с k >= 2
    управляющими: доля 2^-k). Случайный вход задевает его с амплитудой около 2^{-k/2}, и малую ошибку в нём
    не видно. Строим вход обратным прогоном: берём базисное состояние y, где управляющие кубиты гейта стоят
    в нужном значении, и прогоняем через обратный префикс схемы: s = P^dagger |y>. Для обратимых префиксов это
    базисный вход; в общем случае — состояние, у которого вся амплитуда приходит в «включённый» гейт.
    """
    N = ref_qc.num_qubits
    out = []
    qidx = {q: i for i, q in enumerate(ref_qc.qubits)}
    for k, inst in enumerate(ref_qc.data):
        op = inst.operation
        nc = getattr(op, "num_ctrl_qubits", 0)
        if nc < min_k:
            continue
        qs = [qidx[q] for q in inst.qubits]
        ctrls, state = qs[:nc], int(op.ctrl_state)
        prefix = ref_qc.copy_empty_like()
        for i2 in ref_qc.data[:k]:
            prefix.append(i2.operation, i2.qubits, i2.clbits)
        try:
            back = lower(prefix.inverse())
        except Exception:
            continue
        targ = qs[nc:]
        for t_bits in range(1 << len(targ)) if len(targ) <= 1 else [None] * per_gate:
            # оба значения целевого кубита: у фазовых гейтов (MCZ, MCP) срабатывает только |1>
            y = int(rng.integers(0, 1 << min(d_in, N))) if d_in else 0
            for i, c in enumerate(ctrls):
                y = (y | (1 << c)) if (state >> i) & 1 else (y & ~(1 << c))
            if t_bits is not None:
                for i, t in enumerate(targ):
                    y = (y | (1 << t)) if (t_bits >> i) & 1 else (y & ~(1 << t))
            psi = np.zeros((1 << N, 1), dtype=complex)
            psi[y, 0] = 1
            sim.run_unitary(back, psi)
            s = psi[: 1 << d_in]
            nrm = np.linalg.norm(s)
            if nrm > 0.3:
                out.append(s / nrm)
        if len(out) >= limit:
            break
    return np.concatenate(out, axis=1) if out else np.zeros((1 << d_in, 0), dtype=complex)
