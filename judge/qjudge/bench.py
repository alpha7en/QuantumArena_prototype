"""Замеры времени проверки одной отправки и пропускной способности при W потоках.

    python -m qjudge.bench            # → judge/results/bench.json

Отправка = верное решение задачи (худший случай для времени: проверка не обрывается на первом провале).
Для каждой задачи меряются:
  * build — построение схем решением участника (то, что идёт в изолированном исполнителе);
  * v1    — проверка как в sakit/verify.py (сетка банка, Operator/Statevector Qiskit);
  * v2    — новый движок, сетка банка, 2 случайных входа;
  * v2d   — новый движок, параметры из алгоритма составления тестов (experiment.json), 2 случайных входа.
Плюс накладные расходы изоляции: fork прогретого процесса с импортированным Qiskit.
"""
from __future__ import annotations

import json
import os
import statistics
import time

import numpy as np

from . import bank as B
from . import check as chk

OUT = os.path.join(os.path.dirname(__file__), "..", "results")


def timed(fn, reps=3):
    best = float("inf")
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


def check_only(task, circuits, specs, engine, tests="random2"):
    phase = B.sakit.RELATIONS[task.relation]
    for (p, qc), (W, d_in, d_out) in zip(circuits, specs):
        B.sakit.check_limits(qc, task.card, p)
        if engine == "v1":
            B.sakit.check_isometry(qc, W, d_in, d_out, phase)
        else:
            chk.check_isometry(qc, W, d_in, d_out, phase, tests, rng=np.random.default_rng(1))


def fork_overhead(reps=30):
    import multiprocessing as mp
    ctx = mp.get_context("fork")

    def child(q):
        q.put(1)

    ts = []
    for _ in range(reps):
        q = ctx.Queue()
        t0 = time.perf_counter()
        p = ctx.Process(target=child, args=(q,))
        p.start()
        q.get()
        p.join()
        ts.append(time.perf_counter() - t0)
    return statistics.median(ts)


def main():
    designed = {}
    exp = os.path.join(OUT, "experiment.json")
    if os.path.exists(exp):
        designed = {k: v.get("designed") for k, v in json.load(open(exp))["summary"].items()}
    rows = []
    for task in B.all_tasks():
        if task.custom:
            t_v1 = timed(lambda: B.judge(task, task.ref.solve, engine="v1"), reps=1 if task.id == "SA-038" else 3)
            t_v2 = timed(lambda: B.judge(task, task.ref.solve, engine="v2"))
            rows.append({"task": task.id, "kind": "custom", "v1": t_v1, "v2": t_v2, "v2d": t_v2, "build": None})
            continue
        grid = task.grid
        dgrid = designed.get(task.id) or grid
        build = timed(lambda: [task.ref.solve(**p) for p in grid])
        circ = [(p, task.ref.solve(**p)) for p in grid]
        dcirc = [(p, task.ref.solve(**p)) for p in dgrid]
        specs = [task.check.spec(**p) for p in grid]
        dspecs = [task.check.spec(**p) for p in dgrid]
        t_v1 = timed(lambda: check_only(task, circ, specs, "v1"))
        t_v2 = timed(lambda: check_only(task, circ, specs, "v2"))
        t_v2d = timed(lambda: check_only(task, dcirc, dspecs, "v2"))
        rows.append({"task": task.id, "kind": task.relation, "build": build, "v1": t_v1, "v2": t_v2, "v2d": t_v2d,
                     "grid": len(grid), "designed": len(dgrid)})
        print(task.id, f"build {build*1e3:.2f} v1 {t_v1*1e3:.2f} v2 {t_v2*1e3:.2f} v2d {t_v2d*1e3:.2f} мс", flush=True)
    fork = fork_overhead()
    t0 = time.perf_counter()
    import subprocess
    import sys
    subprocess.run([sys.executable, "-c", "import qiskit, numpy"], check=True)
    cold = time.perf_counter() - t0
    json.dump({"rows": rows, "fork_s": fork, "cold_python_qiskit_s": cold}, open(os.path.join(OUT, "bench.json"), "w"),
              indent=1)
    print("fork", fork, "cold", cold)


if __name__ == "__main__":
    main()
