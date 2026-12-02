"""Выбор параметров тестов для задач-генераторов и план тестов для каждой задачи банка.

При фиксированных параметрах входы уже не узкое место (см. README): один плотный случайный вход ловит любую
ошибку, кроме малых ошибок в редко срабатывающих гейтах, для которых есть входы-активаторы. Узкое место —
при каких параметрах проверять. Ошибка вида `range(n - 1)` вместо `range(n)` или `n // 2` вместо
`(n + 1) // 2` проявляется только при некоторых n.

Алгоритм (логика из ветки judge-v2, testgen.py, на ядре judge2):
  1. Кандидаты — сетка банка плюс все допустимые значения параметров-размеров из карточки
     (кандидат допустим, если эталон на нём принят).
  2. Мутанты кода эталона (judge2.mutate, AST): сдвиг констант, сравнения, арифметика, гейты, аргументы.
  3. Матрица K[мутант, кандидат]: ловит ли кандидат мутанта (полная проверка при d_in <= 6, иначе 2 плотных
     входа и активаторы).
  4. Жадное взвешенное покрытие с ценой 2^N: каждый обучающий мутант ловится двумя наборами (где возможно),
     плюс края по каждому размеру.
План задачи — выбранные параметры и рецепт входов; сохраняется в judge2/test_plan.json.
"""
from __future__ import annotations

import importlib.util
import math
import os
import sys
from dataclasses import dataclass

import numpy as np
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.join(ROOT, "bank", "core")
sys.path.insert(0, os.path.join(ROOT, "bank", "tools"))

from . import kit  # noqa: E402

sys.modules.setdefault("sakit", kit)
from . import shots  # noqa: E402
from .ir import lower  # noqa: E402

FULL_LIMIT = 6


@dataclass
class Task:
    id: str
    folder: str
    card: dict
    check: object
    ref: object
    relation: str

    @property
    def grid(self):
        return list(getattr(self.check, "GRID", []))

    @property
    def custom(self):
        return hasattr(self.check, "verify")

    @property
    def phase(self):
        return kit.RELATIONS.get(self.relation, "global")


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_task(folder):
    d = os.path.basename(folder)
    card = yaml.safe_load(open(os.path.join(folder, "task.yaml"), encoding="utf-8"))
    rel = card["facets"]["check"]
    if rel == "score":
        rel = card["scoring"]["relation"]
    return Task(card["id"], folder, card, _load(os.path.join(folder, "check.py"), f"chk_{d}"),
                _load(os.path.join(folder, "reference.py"), f"ref_{d}"), rel)


def all_tasks(pick=None):
    out = []
    for d in sorted(os.listdir(CORE)):
        p = os.path.join(CORE, d)
        if os.path.isdir(p) and (not pick or any(x in d for x in pick)):
            out.append(load_task(p))
    return out


# ---------------------------------------------------------------- кандидаты и истина


def size_params(task):
    return [p for p in (task.card["facets"].get("params") or []) if p.get("kind") == "size" and p.get("range")]


def candidate_params(task, max_per_param=40):
    out, seen = [], set()

    def add(p):
        key = tuple(sorted((k, repr(v)) for k, v in p.items()))
        if key in seen:
            return
        try:
            task.check.spec(**p)
        except Exception:  # noqa: BLE001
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


class _I:  # экземпляр для shots.activation_inputs / verdict
    pass


def inputs_for(task, params, spec, rng, full_limit=FULL_LIMIT):
    """Рецепт входов: все базисные при d_in <= full_limit, иначе 2 плотных случайных + активаторы эталона."""
    W, d_in, d_out = spec
    if d_in <= full_limit:
        return shots.basis(d_in, range(1 << d_in))
    S = [shots.haar(d_in, 2, rng)]
    try:
        act = shots.activation_inputs(task.ref.solve(**params), d_in, rng, limit=16)
        if act.shape[1]:
            S.append(act)
    except Exception:  # noqa: BLE001
        pass
    return np.concatenate(S, axis=1)


def status(task, solve, params, spec, S):
    """ok | limit | wrong | crash на одном наборе параметров."""
    W, d_in, d_out = spec
    try:
        qc = solve(**params)
        ok, _ = kit.check_limits(qc, task.card, params)
        if not ok:
            return "limit"
        prog = lower(qc)
        if prog.n < max(d_in, d_out):
            return "wrong"
        ok, _ = shots.verdict(prog, np.asarray(W, dtype=complex), S, d_out, task.phase)
        return "ok" if ok else "wrong"
    except Exception:  # noqa: BLE001
        return "crash"


def cost(spec):
    W, d_in, d_out = spec
    return 2.0 ** max(int(round(math.log2(W.shape[0]))), d_in)


def extreme_params(task, candidates):
    out = set()
    for sp in size_params(task):
        vals = [(p.get(sp["name"]), j) for j, p in enumerate(candidates) if sp["name"] in p]
        if vals:
            out.add(min(vals)[1])
            out.add(max(vals)[1])
    return out


def design_params(task, kill_sets, candidates, specs, cover=2, extremes=True):
    chosen = sorted(extreme_params(task, candidates)) if extremes else []
    need = {}
    for ks in kill_sets:
        for m in ks:
            need[m] = need.get(m, 0) + 1
    need = {m: min(cover, c) for m, c in need.items()}
    got = {m: 0 for m in need}
    for j in chosen:
        for m in kill_sets[j]:
            got[m] += 1
    while any(got[m] < need[m] for m in need):
        best, best_val = None, 0.0
        for j, ks in enumerate(kill_sets):
            if j in chosen:
                continue
            gain = sum(1 for m in ks if got[m] < need[m])
            if gain and gain / cost(specs[j]) > best_val:
                best, best_val = j, gain / cost(specs[j])
        if best is None:
            break
        chosen.append(best)
        for m in kill_sets[best]:
            got[m] += 1
    return sorted(chosen)


def judge_plan(task, solve, plan_params, rng):
    """Проверка решения по плану: все выбранные наборы параметров, входы по рецепту."""
    for p in plan_params:
        spec = task.check.spec(**p)
        S = inputs_for(task, p, spec, rng)
        if status(task, solve, p, spec, S) != "ok":
            return False
    return True
