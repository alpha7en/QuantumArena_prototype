"""Эксперимент: датасет мутантов по всему банку и сравнение стратегий тестов.

    python -m qjudge.experiment                 # все задачи → judge/results/experiment.json и .md

Для задач со спецификацией (spec/GRID):
  * кандидаты в параметры — вся допустимая сетка размеров из карточки;
  * правда о мутанте — полная проверка на всех кандидатах;
  * мутанты делятся 50/50 на обучающих (по ним выбираются параметры) и контрольных (по ним меряем);
  * стратегии: bank_full (сетка банка, все базисные входы — как sakit), bank_r1, bank_r2 (сетка банка,
    1–2 случайных входа), design_r2 (выбранные параметры + 2 случайных входа), all_r2 (все кандидаты).
Для задач с собственной функцией verify мутанты прогоняются через неё (доля пойманных и время).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time

import numpy as np

from . import bank as B
from . import check as chk
from . import fastkit, mutate, testgen

OUT = os.path.join(os.path.dirname(__file__), "..", "results")


def _hash_half(s):
    return int(hashlib.sha1(s.encode()).hexdigest(), 16) % 2


def run_strategy(task, solve, params_list, specs, tests):
    t0 = time.perf_counter()
    phase = B.sakit.RELATIONS[task.relation]
    verdict = True
    try:
        for p, (W, d_in, d_out) in zip(params_list, specs):
            qc = solve(**p)
            ok, _ = B.sakit.check_limits(qc, task.card, p)
            if not ok:
                verdict = False
                break
            r = chk.check_isometry(qc, W, d_in, d_out, phase, tests, rng=np.random.default_rng(1))
            if not r.ok:
                verdict = False
                break
    except Exception:  # noqa: BLE001
        verdict = False
    return verdict, time.perf_counter() - t0


def spec_task(task, rows, summary):
    cands = testgen.candidate_params(task)
    specs = [task.check.spec(**p) for p in cands]
    # кандидат допустим, только если эталон на нём принят (иначе параметры вне области задачи)
    ref_st = testgen.ground_truth(task, task.ref.solve, cands, specs, task.relation, B.sakit)
    keep = [i for i, st in enumerate(ref_st) if st == "ok"]
    cands, specs = [cands[i] for i in keep], [specs[i] for i in keep]
    grid_idx = [i for i, p in enumerate(cands) if p in task.grid]
    ms = mutate.mutants(task.id, open(os.path.join(task.folder, "reference.py"), encoding="utf-8").read())
    gt = {}
    for m in ms:
        try:
            m.solve = mutate.load_solve(m.source)
        except Exception:  # noqa: BLE001
            continue
        gt[id(m)] = testgen.ground_truth(task, m.solve, cands, specs, task.relation, B.sakit)
    ms = [m for m in ms if id(m) in gt]
    # класс мутанта
    for m in ms:
        st = gt[id(m)]
        m.cls = ("crash" if "crash" in st else "limit" if "limit" in st else "wrong" if "wrong" in st else "equiv")
        m.half = _hash_half(m.source)
    train = [m for m in ms if m.cls == "wrong" and m.half == 0]
    kill_sets = [set(k for k, m in enumerate(train) if gt[id(m)][j] == "wrong") for j in range(len(cands))]
    chosen = testgen.design_params(task, kill_sets, cands, specs, cover=2, extremes=True)
    if not chosen:
        chosen = grid_idx[:1] or [0]
    strategies = {
        "bank_full": ([cands[i] for i in grid_idx], [specs[i] for i in grid_idx], "full"),
        "bank_r1": ([cands[i] for i in grid_idx], [specs[i] for i in grid_idx], "random1"),
        "bank_r2": ([cands[i] for i in grid_idx], [specs[i] for i in grid_idx], "random2"),
        "design_r2": ([cands[i] for i in chosen], [specs[i] for i in chosen], "random2"),
        "all_r2": (cands, specs, "random2"),
    }
    # время на верном решении
    ref_time = {}
    for name, (pl, sp, tests) in strategies.items():
        ok, dt = run_strategy(task, task.ref.solve, pl, sp, tests)
        ref_time[name] = (ok, dt)
    for m in ms:
        row = {"task": task.id, "relation": task.relation, "kind": m.kind, "desc": m.desc, "line": m.line,
               "cls": m.cls, "half": m.half,
               "wrong_at": [cands[j] for j, s in enumerate(gt[id(m)]) if s == "wrong"][:6]}
        if m.cls in ("wrong", "equiv"):
            for name, (pl, sp, tests) in strategies.items():
                ok, _ = run_strategy(task, m.solve, pl, sp, tests)
                row[name] = not ok   # True = пойман
        rows.append(row)
    summary[task.id] = {
        "relation": task.relation, "candidates": len(cands), "grid": [cands[i] for i in grid_idx],
        "designed": [cands[i] for i in chosen], "mutants": len(ms),
        "classes": {c: sum(1 for m in ms if m.cls == c) for c in ("wrong", "equiv", "limit", "crash")},
        "ref_ok": {k: v[0] for k, v in ref_time.items()}, "ref_ms": {k: round(v[1] * 1e3, 3) for k, v in ref_time.items()},
    }


def custom_task(task, rows, summary):
    ms = mutate.mutants(task.id, open(os.path.join(task.folder, "reference.py"), encoding="utf-8").read())
    caught = 0
    t0 = time.perf_counter()
    ok_ref, _ = B.safe(task, task.ref.solve, engine="v2")
    t_ref = time.perf_counter() - t0
    n = 0
    for m in ms:
        try:
            m.solve = mutate.load_solve(m.source)
        except Exception:  # noqa: BLE001
            continue
        n += 1
        ok, _ = B.safe(task, m.solve, engine="v2")
        caught += not ok
        rows.append({"task": task.id, "relation": "custom", "kind": m.kind, "desc": m.desc, "line": m.line,
                     "cls": "custom", "custom_caught": not ok})
    summary[task.id] = {"relation": "custom", "mutants": n, "caught": caught, "ref_ok": ok_ref,
                        "ref_ms": round(t_ref * 1e3, 3)}


def main():
    os.makedirs(OUT, exist_ok=True)
    rows, summary = [], {}
    pick = sys.argv[1:] or None
    t_all = time.perf_counter()
    for task in B.all_tasks(pick):
        t0 = time.perf_counter()
        try:
            (custom_task if task.custom else spec_task)(task, rows, summary)
        except Exception as e:  # noqa: BLE001
            summary[task.id] = {"error": f"{type(e).__name__}: {e}"}
        print(f"{task.id} {time.perf_counter() - t0:6.2f} с  {summary[task.id].get('mutants', '-')}", flush=True)
    json.dump({"rows": rows, "summary": summary, "seconds": time.perf_counter() - t_all},
              open(os.path.join(OUT, "experiment.json"), "w"), ensure_ascii=False, indent=1, default=str)
    print(f"готово за {time.perf_counter() - t_all:.1f} с, строк {len(rows)}")


_ = fastkit  # noqa

if __name__ == "__main__":
    main()
