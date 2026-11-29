"""Составление тестов («шотов») под узкие места задачи.

Тест задачи — пара (параметры, входные состояния). Алгоритм работает «в обратную сторону» от ошибок:

1. Из эталона строятся мутанты (`mutate.py`) — почти верные решения с типичными ошибками.
2. Для каждого мутанта и каждого кандидата в параметры (вся сетка размеров из карточки) считается,
   ловит ли этот кандидат ошибку. Это матрица убийств K[мутант, кандидат].
3. Жадное взвешенное покрытие множеств выбирает минимальный набор кандидатов, который ловит всех
   «обучающих» мутантов, с весом по цене симуляции (~2^N). Так в тесты попадают именно узкие места:
   n=2 (вырожденный край), нечётные n, n на границе ветвления, максимальный n — ровно те, где ошибки
   реально проявляются, а не случайный набор.
4. Внутри выбранных параметров вход берётся случайный плотный (2 вектора, одна общая фаза). Это не
   «случайная генерация шотов»: для фиксированных параметров один такой вход ловит любую ошибку с
   вероятностью 1 (docs/JUDGE_V2.md). Для диагностики (понятный участнику контрпример) и для быстрого
   классического движка дополнительно строится минимальный набор базисных и «фазовых» входов тем же
   покрытием (`design_inputs`).
"""
from __future__ import annotations

import itertools
import math

import numpy as np

from . import check as chk
from .ir import lower

GT_FULL_LIMIT = 6      # до 2^6 входов — правда по всем базисным входам, дальше — 4 случайных (полно с вероятностью 1)


def size_params(task):
    return [p for p in (task.card["facets"].get("params") or []) if p.get("kind") == "size" and p.get("range")]


def candidate_params(task, max_per_param=40):
    """Сетка банка + все допустимые значения размеров из карточки (с остальными параметрами из сетки)."""
    out, seen = [], set()

    def add(p):
        key = tuple(sorted((k, repr(v)) for k, v in p.items()))
        if key in seen:
            return
        try:
            W, d_in, d_out = task.check.spec(**p)
        except Exception:  # noqa: BLE001 — параметры вне области задачи
            return
        seen.add(key)
        out.append(p)

    for p in task.grid:
        add(dict(p))
    for sp in size_params(task):
        lo, hi = sp["range"]
        values = list(range(lo, hi + 1))
        if len(values) > max_per_param:
            values = sorted(set(values[:10] + values[-10:] + values[:: max(1, len(values) // 20)]))
        for base in task.grid:
            for v in values:
                q = dict(base)
                q[sp["name"]] = v
                add(q)
    return out


def ground_truth(task, solve, params_list, specs, relation, sakit):
    """Статус решения на каждом кандидате: ok | limit | wrong | crash (полная проверка или 4 случайных входа)."""
    phase = sakit.RELATIONS[relation]
    status = []
    for p, (W, d_in, d_out) in zip(params_list, specs):
        try:
            qc = solve(**p)
            ok, _ = sakit.check_limits(qc, task.card, p)
            if not ok:
                status.append("limit")
                continue
            tests = "full" if d_in <= GT_FULL_LIMIT and qc.num_qubits <= 16 else "random4"
            r = chk.check_isometry(qc, W, d_in, d_out, phase, tests, rng=np.random.default_rng(777))
            status.append("ok" if r.ok else "wrong")
        except Exception:  # noqa: BLE001
            status.append("crash")
            status += ["crash"] * (len(params_list) - len(status))   # дальше не тратим время
            break
    return status


def cost(task, p, specs_i):
    W, d_in, d_out = specs_i
    n = max(int(round(math.log2(W.shape[0]))), d_in)
    return 2.0 ** n


def extreme_params(task, candidates):
    """Края сетки: наименьший и наибольший размер по каждому параметру-размеру (типичные узкие места)."""
    out = set()
    for sp in size_params(task):
        vals = [(p.get(sp["name"]), j) for j, p in enumerate(candidates) if sp["name"] in p]
        if vals:
            out.add(min(vals)[1])
            out.add(max(vals)[1])
    return out


def design_params(task, kill_sets, candidates, specs, must=(), cover=1, extremes=False):
    """Жадное взвешенное покрытие: какие параметры брать в тесты.

    kill_sets[j] — множество мутантов, которых ловит кандидат j. cover=2 требует, чтобы каждый мутант
    ловился двумя разными наборами параметров (если это возможно): так выбор меньше подгоняется под
    конкретных обучающих мутантов. extremes=True добавляет края сетки размеров."""
    chosen = list(must) + (sorted(extreme_params(task, candidates)) if extremes else [])
    chosen = list(dict.fromkeys(chosen))
    need = {}
    for j, ks in enumerate(kill_sets):
        for m in ks:
            need[m] = need.get(m, 0) + 1
    need = {m: min(cover, c) for m, c in need.items()}
    got = {m: 0 for m in need}
    for j in chosen:
        for m in kill_sets[j]:
            got[m] = got.get(m, 0) + 1
    while any(got[m] < need[m] for m in need):
        best, best_val = None, 0.0
        for j, ks in enumerate(kill_sets):
            if j in chosen:
                continue
            gain = sum(1 for m in ks if got[m] < need[m])
            if gain == 0:
                continue
            val = gain / cost(task, candidates[j], specs[j])
            if val > best_val:
                best, best_val = j, val
        if best is None:
            break
        chosen.append(best)
        for m in kill_sets[best]:
            got[m] += 1
    return sorted(chosen)


# ---------------------------------------------------------------- входы внутри одного набора параметров

def input_pool(d):
    """Кандидаты во входы на d кубитах: базисные |x>, «фазовые пробы» (|x>+|y>)/√2 для соседей по одному
    биту (ловят относительную фазу между входами) и |+…+>."""
    cols, names = [], []
    D = 1 << d
    for x in range(D):
        v = np.zeros(D, dtype=complex)
        v[x] = 1
        cols.append(v)
        names.append(f"|{x:0{d}b}>" if d else "|>")
    for x in range(D):
        for b in range(d):
            y = x ^ (1 << b)
            if y > x:
                v = np.zeros(D, dtype=complex)
                v[x] = v[y] = 1 / math.sqrt(2)
                cols.append(v)
                names.append(f"(|{x:0{d}b}>+|{y:0{d}b}>)/√2")
    v = np.ones(D, dtype=complex) / math.sqrt(D)
    cols.append(v)
    names.append("|+…+>")
    return np.stack(cols, axis=1), names


def kills_per_input(qc, W, d_in, d_out, phase, X):
    """Какие входы набора X по отдельности отличают схему от спецификации (с точностью до фазы входа)."""
    N = qc.num_qubits
    from . import sim
    out = sim.run_batch(lower(qc), N, chk.embed(X, d_in, N))
    top, rest = out[: 1 << d_out], out[1 << d_out:]
    E = W @ X
    leak = np.linalg.norm(rest, axis=0) > 1e-5 if rest.size else np.zeros(X.shape[1], bool)
    if phase == "exact":
        bad = np.linalg.norm(top - E, axis=0) > 1e-5
    else:
        ov = np.abs(np.sum(np.conj(E) * top, axis=0))
        bad = np.abs(ov - np.sum(np.abs(E) ** 2, axis=0)) > 1e-5
    return leak | bad


def design_inputs(kill_matrix):
    """Жадное покрытие по входам: kill_matrix (мутанты × входы, bool). Возвращает индексы входов."""
    M = np.asarray(kill_matrix, bool)
    alive = M.any(axis=1)
    chosen = []
    covered = np.zeros(M.shape[0], bool)
    while (covered | ~alive).sum() < M.shape[0]:
        gain = (M & ~covered[:, None]).sum(axis=0)
        j = int(np.argmax(gain))
        if gain[j] == 0:
            break
        chosen.append(j)
        covered |= M[:, j]
    return chosen


_ = itertools  # noqa
