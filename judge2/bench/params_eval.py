"""Мутанты кода эталона по всему банку: какие параметры проверять и насколько это сильнее сетки банка.

    OMP_NUM_THREADS=1 python -m judge2.bench.params_eval [--json out.json] [--plan judge2/test_plan.json]

Для задач со спецификацией: кандидаты — вся допустимая сетка размеров; истина о мутанте — проверка на всех
кандидатах; мутанты делятся пополам (по хэшу кода) на обучающих и контрольных. Стратегии на контрольных:
  bank_full — сетка банка, все базисные входы (как sakit, но поточечно);
  bank_r1   — сетка банка, 1 плотный вход;
  plan      — выбранные параметры, входы по рецепту (все базисные при d_in <= 6, иначе 2 плотных + активаторы);
  all       — все кандидаты, тот же рецепт.
Для задач со своей verify мутанты прогоняются через неё.
"""
import argparse
import hashlib
import json
import multiprocessing as mp
import os
import time

import numpy as np

from judge2 import kit, mutate, params, shots

STRATS = ["bank_full", "bank_r1", "plan", "all"]


def half(src):
    return int(hashlib.sha1(src.encode()).hexdigest(), 16) % 2


def run(task, solve, plist, specs, inputs):
    t = time.perf_counter()
    ok = True
    for p, sp, S in zip(plist, specs, inputs):
        if params.status(task, solve, p, sp, S) != "ok":
            ok = False
            break
    return ok, time.perf_counter() - t


def spec_task(task):
    rng = np.random.default_rng(int(hashlib.sha1(task.id.encode()).hexdigest()[:8], 16))
    cands = params.candidate_params(task)
    specs = [task.check.spec(**p) for p in cands]
    gt_inputs = [params.inputs_for(task, p, sp, rng, full_limit=8) for p, sp in zip(cands, specs)]
    ref_st = [params.status(task, task.ref.solve, p, sp, S) for p, sp, S in zip(cands, specs, gt_inputs)]
    keep = [i for i, s in enumerate(ref_st) if s == "ok"]
    cands = [cands[i] for i in keep]
    specs = [specs[i] for i in keep]
    gt_inputs = [gt_inputs[i] for i in keep]
    grid_idx = [i for i, p in enumerate(cands) if p in task.grid]
    src = open(os.path.join(task.folder, "reference.py"), encoding="utf-8").read()
    ms = []
    for m in mutate.mutants(task.id, src):
        try:
            m.solve = mutate.load_solve(m.source)
        except Exception:  # noqa: BLE001
            continue
        st = []
        for p, sp, S in zip(cands, specs, gt_inputs):
            s = params.status(task, m.solve, p, sp, S)
            st.append(s)
            if s == "crash":
                st += ["crash"] * (len(cands) - len(st))
                break
        m.gt = st
        m.cls = "crash" if "crash" in st else "limit" if "limit" in st else "wrong" if "wrong" in st else "equiv"
        m.half = half(m.source)
        ms.append(m)
    train = [m for m in ms if m.cls == "wrong" and m.half == 0]
    kill = [set(k for k, m in enumerate(train) if m.gt[j] == "wrong") for j in range(len(cands))]
    chosen = params.design_params(task, kill, cands, specs) or (grid_idx[:1] or [0])
    full_in = [shots.basis(sp[1], range(1 << sp[1])) for sp in specs]
    r1_in = [shots.haar(sp[1], 1, rng) if sp[1] else np.ones((1, 1), complex) for sp in specs]
    rec_in = [params.inputs_for(task, p, sp, rng) for p, sp in zip(cands, specs)]
    strat = {
        "bank_full": (grid_idx, full_in),
        "bank_r1": (grid_idx, r1_in),
        "plan": (chosen, rec_in),
        "all": (list(range(len(cands))), rec_in),
    }
    res = {"task": task.id, "candidates": len(cands), "grid": [cands[i] for i in grid_idx],
           "plan": [cands[i] for i in chosen], "classes": {}, "caught": {}, "false_reject": {}, "ref_ms": {},
           "missed": {}}
    for c in ("wrong", "equiv", "limit", "crash"):
        res["classes"][c] = sum(1 for m in ms if m.cls == c)
    hold = [m for m in ms if m.half == 1 and m.cls in ("wrong", "equiv")]
    for name, (idx, ins) in strat.items():
        pl, sp, S = [cands[i] for i in idx], [specs[i] for i in idx], [ins[i] for i in idx]
        ok, dt = run(task, task.ref.solve, pl, sp, S)
        res["ref_ms"][name] = 1000 * dt
        assert ok, (task.id, name)
        caught = fr = 0
        missed = []
        for m in hold:
            okm, _ = run(task, m.solve, pl, sp, S)
            if m.cls == "wrong":
                caught += not okm
                if okm:
                    missed.append(f"строка {m.line}: {m.desc}; неверен при "
                                  f"{[cands[j] for j, s in enumerate(m.gt) if s == 'wrong'][:3]}")
            else:
                fr += not okm
        res["caught"][name] = caught
        res["false_reject"][name] = fr
        res["missed"][name] = missed
    res["holdout_wrong"] = sum(1 for m in hold if m.cls == "wrong")
    res["holdout_equiv"] = sum(1 for m in hold if m.cls == "equiv")
    return res


def custom_task(task):
    src = open(os.path.join(task.folder, "reference.py"), encoding="utf-8").read()
    ok_ref, _ = task.check.verify(task.ref.solve, task.card, kit)
    n = caught = 0
    for m in mutate.mutants(task.id, src):
        try:
            solve = mutate.load_solve(m.source)
            ok, _ = task.check.verify(solve, task.card, kit)
        except Exception:  # noqa: BLE001
            ok = False
        n += 1
        caught += not ok
    return {"task": task.id, "custom": True, "ref_ok": ok_ref, "mutants": n, "caught": caught}


def one(folder):
    task = params.load_task(folder)
    try:
        return custom_task(task) if task.custom else spec_task(task)
    except Exception as e:  # noqa: BLE001
        return {"task": task.id, "error": f"{type(e).__name__}: {e}"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("--plan")
    ap.add_argument("pick", nargs="*")
    args = ap.parse_args()
    folders = [t.folder for t in params.all_tasks(args.pick or None)]
    t0 = time.perf_counter()
    with mp.get_context("fork").Pool(os.cpu_count()) as pool:
        out = pool.map(one, folders, chunksize=1)
    print(f"задач: {len(out)}, {time.perf_counter() - t0:.1f} с")
    errs = [r for r in out if "error" in r]
    for r in errs:
        print("  ошибка", r["task"], r["error"])
    sp = [r for r in out if "holdout_wrong" in r]
    cu = [r for r in out if r.get("custom")]
    W = sum(r["holdout_wrong"] for r in sp)
    E = sum(r["holdout_equiv"] for r in sp)
    print(f"\nзадачи со спецификацией: {len(sp)}; контрольных неверных мутантов {W}, эквивалентных {E}")
    print("| стратегия | наборов параметров | поймано | ложные отказы | время на эталоне, мс |")
    print("|---|---|---|---|---|")
    for s in STRATS:
        k = sum(len(r["grid"]) if s.startswith("bank") else len(r["plan"]) if s == "plan" else r["candidates"]
                for r in sp)
        c = sum(r["caught"][s] for r in sp)
        f = sum(r["false_reject"][s] for r in sp)
        t = sum(r["ref_ms"][s] for r in sp)
        print(f"| {s} | {k} | {c}/{W} ({100 * c / max(W, 1):.1f} %) | {f}/{E} | {t:.0f} |")
    print("\nпропуски сетки банка (bank_full), которые план ловит:")
    for r in sp:
        for m in r["missed"]["bank_full"]:
            if m not in r["missed"]["plan"]:
                print(f"  {r['task']}: {m}")
    print("пропуски плана:")
    for r in sp:
        for m in r["missed"]["plan"]:
            print(f"  {r['task']}: {m}")
    n = sum(r["mutants"] for r in cu)
    c = sum(r["caught"] for r in cu)
    print(f"\nзадачи со своей verify: {len(cu)}, мутантов {n}, отклонено {c}, прошли {n - c}")
    for r in cu:
        if r["mutants"] - r["caught"]:
            print(f"  {r['task']}: прошли {r['mutants'] - r['caught']} из {r['mutants']}")
    if args.plan:
        plan = {r["task"]: {"params": r["plan"], "inputs": "все базисные при d_in <= 6, иначе 2 плотных + активаторы"}
                for r in sp}
        json.dump(plan, open(args.plan, "w"), ensure_ascii=False, indent=1)
    if args.json:
        json.dump(out, open(args.json, "w"), ensure_ascii=False, default=str)


if __name__ == "__main__":
    main()
