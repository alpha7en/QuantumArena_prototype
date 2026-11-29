"""Сила тестовых входов на датасете judge2.dataset (~1000 экземпляров).

    OMP_NUM_THREADS=1 python -m judge2.bench.shots_eval [--target 1000] [--json out.json]

Для каждого экземпляра: истина по полной проверке; обучающие мутанты (другое зерно) — только для targeted;
проверяемые — мутанты датасета (отложенные) и решения людей из банка. Считаем долю пойманных неверных,
ложные отказы на верных вариантах и число входов.
"""
import argparse
import collections
import json
import multiprocessing as mp
import os
import time

import numpy as np

from judge2 import dataset, shots
from judge2.ir import Unsupported, lower

STRATS = ["full", "rand1", "rand2", "basis4", "basis8", "struct", "targeted"]
INSTS = []


def eval_one(i):
    inst = INSTS[i]
    rng = np.random.default_rng(1000 + i)
    res = {"id": inst.id, "family": inst.family, "d_in": inst.d_in, "n": inst.ref.num_qubits, "rows": []}
    progs = {}
    for name, qc in list(inst.wrong.items()) + [("correct:" + k, v) for k, v in inst.correct.items()]:
        try:
            p = lower(qc)
            truth = shots.ground_truth(p, inst)
        except (Unsupported, Exception):
            continue
        progs[name] = (p, truth)
    # обучающие мутанты: те же операторы, другое зерно
    train = []
    trng = np.random.default_rng(50_000 + i)
    for op in dataset.OPERATORS:
        for _ in range(2):
            m = dataset.mutate(inst.ref, op, trng)
            if m is None:
                continue
            try:
                if not shots.ground_truth(lower(m), inst):
                    train.append(m)
            except Exception:
                pass
    S = {}
    t_prep = time.perf_counter()
    for st in STRATS:
        if st == "targeted":
            S[st] = shots.targeted(inst, train, rng)
        else:
            S[st] = shots.strategy_inputs(st, inst, rng)
    res["t_targeted_prep"] = time.perf_counter() - t_prep
    res["k"] = {st: int(S[st].shape[1]) for st in STRATS}
    for name, (p, truth) in progs.items():
        row = {"name": name, "truth": bool(truth), "human": name in inst.human,
               "correct_variant": name.startswith("correct:"), "op": name.split("#")[0]}
        for st in STRATS:
            t = time.perf_counter()
            ok, dev = shots.verdict(p, inst.W, S[st], inst.d_out, inst.phase)
            row[st] = bool(ok)
            row["dev_" + st] = float(min(dev, 10.0))
            row["t_" + st] = time.perf_counter() - t
        res["rows"].append(row)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, default=1000)
    ap.add_argument("--json")
    ap.add_argument("--procs", type=int, default=os.cpu_count())
    args = ap.parse_args()
    t0 = time.perf_counter()
    global INSTS
    INSTS = dataset.build(args.target, seed=0)
    n_circ = sum(len(x.wrong) + len(x.correct) for x in INSTS)
    print(f"датасет: {len(INSTS)} экземпляров, {n_circ} схем-кандидатов, сборка {time.perf_counter() - t0:.1f} с",
          flush=True)
    fam = collections.Counter(x.family for x in INSTS)
    print("семейства:", dict(fam))
    t0 = time.perf_counter()
    with mp.get_context("fork").Pool(args.procs) as pool:
        results = pool.map(eval_one, range(len(INSTS)), chunksize=4)
    print(f"оценка: {time.perf_counter() - t0:.1f} с")
    report(results)
    if args.json:
        json.dump(results, open(args.json, "w"), ensure_ascii=False)


def report(results):
    rows = [r for res in results for r in res["rows"]]
    wrong = [r for r in rows if not r["truth"]]
    human = [r for r in wrong if r["human"]]
    mut = [r for r in wrong if not r["human"]]
    good = [r for r in rows if r["truth"]]
    print(f"\nсхем: {len(rows)}; неверных по истине: {len(wrong)} (люди {len(human)}, мутанты {len(mut)}); "
          f"верных: {len(good)} (из них эквивалентные мутанты: {sum(1 for r in good if not r['correct_variant'])})")
    print("\n| стратегия | входов в среднем | поймано мутантов | поймано решений людей | ложные отказы | время проверки, мс |")
    print("|---|---|---|---|---|---|")
    for st in STRATS:
        k = np.mean([res["k"][st] for res in results])
        cm = sum(1 for r in mut if not r[st])
        ch = sum(1 for r in human if not r[st])
        fr = sum(1 for r in good if not r[st])
        tm = 1000 * np.mean([r["t_" + st] for r in rows])
        print(f"| {st} | {k:.1f} | {cm}/{len(mut)} ({100 * cm / max(1, len(mut)):.2f} %) | {ch}/{len(human)} | "
              f"{fr}/{len(good)} | {tm:.2f} |")
    print("\nзапас на пойманных неверных: доля с отклонением < 1e-3 (хрупко) и медиана отклонения")
    for st in STRATS:
        devs = np.array([r["dev_" + st] for r in wrong])
        print(f"  {st:9s} хрупких {100 * np.mean(devs < 1e-3):5.2f} %, медиана {np.median(devs):.3g}, "
              f"1-й процентиль {np.percentile(devs, 1):.3g}")
    print("\nпропуски по операторам мутации (rand1 / basis8 / struct / targeted):")
    by = collections.defaultdict(lambda: collections.Counter())
    for r in mut:
        for st in ("rand1", "basis8", "struct", "targeted"):
            by[r["op"]]["all"] += 0
            if r[st]:
                by[r["op"]][st] += 1
        by[r["op"]]["n"] += 1
    for op, c in sorted(by.items()):
        print(f"  {op:12s} всего {c['n']:5d}: " + " / ".join(str(c[s]) for s in ("rand1", "basis8", "struct", "targeted")))
    print("\nпропуски по семействам (rand1 / basis8 / targeted):")
    byf = collections.defaultdict(collections.Counter)
    for res in results:
        for r in res["rows"]:
            if r["truth"]:
                continue
            c = byf[res["family"]]
            c["n"] += 1
            for st in ("rand1", "basis8", "targeted"):
                c[st] += r[st]
    for f, c in sorted(byf.items()):
        print(f"  {f:14s} неверных {c['n']:5d}: {c['rand1']} / {c['basis8']} / {c['targeted']}")
    prep = [res["t_targeted_prep"] for res in results]
    print(f"\nподготовка targeted (офлайн, на экземпляр): медиана {np.median(prep):.2f} с, максимум {max(prep):.2f} с")


if __name__ == "__main__":
    main()
