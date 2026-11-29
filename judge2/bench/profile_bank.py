"""Замер текущего судьи (bank/tools/verify.py + sakit) по этапам.

Запуск из корня репозитория:  python -m judge2.bench.profile_v1 [--kit=judge2] [--json out.json]
Для каждой задачи считает время: загрузка модулей, solve() (сборка схемы), check_limits, spec(),
симуляция (check_isometry / distribution / run_dynamic), отдельно для эталона и для WRONG.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "bank", "tools"))

T0 = time.perf_counter()
if "--kit=judge2" in sys.argv:
    sys.argv.remove("--kit=judge2")
    from judge2 import kit as sakit  # noqa: E402
    sys.modules["sakit"] = sakit
else:
    import sakit  # noqa: E402
import verify  # noqa: E402

verify.sakit = sakit
T_IMPORT = time.perf_counter() - T0

ACC = collections.Counter()
CALLS = collections.Counter()
STACK = []


def timed(name, fn):
    def wrapper(*a, **k):
        STACK.append(name)
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            dt = time.perf_counter() - t
            STACK.pop()
            if not STACK:  # считаем только внешний вызов, без вложенных
                ACC[name] += dt
            CALLS[name] += 1
    return wrapper


for nm in ("check_isometry", "distribution", "run_dynamic", "check_limits", "unitary", "as_gate",
           "reduced_fidelity", "metrics"):
    if hasattr(sakit, nm):
        setattr(sakit, nm, timed(nm, getattr(sakit, nm)))

_orig_load = verify.load_module


def load_module(path, name):
    mod = timed("load", _orig_load)(path, name)
    if name == "reference" and hasattr(mod, "solve"):
        mod.solve = timed("solve", mod.solve)
    if name == "check":
        if hasattr(mod, "spec"):
            mod.spec = timed("spec", mod.spec)
        for k, f in list(getattr(mod, "WRONG", {}).items()):
            mod.WRONG[k] = timed("solve", f)
    return mod


verify.load_module = load_module


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("pick", nargs="*")
    args = ap.parse_args()
    import yaml
    tree = yaml.safe_load(open(os.path.join(verify.BANK, "tree.yaml"), encoding="utf-8"))
    dirs = sorted(d for d in os.listdir(verify.CORE) if os.path.isdir(os.path.join(verify.CORE, d)))
    rows = []
    for d in dirs:
        if args.pick and not any(p in d for p in args.pick):
            continue
        ACC.clear()
        CALLS.clear()
        t = time.perf_counter()
        task, ok, msg = verify.verify_task(os.path.join(verify.CORE, d), tree)
        total = time.perf_counter() - t
        n_wrong = msg.rsplit(":", 1)[-1].strip() if ok else "?"
        row = {"task": d, "ok": ok, "total": total, "wrong": n_wrong, **{k: ACC[k] for k in ACC},
               "calls": dict(CALLS)}
        rows.append(row)
    stages = ["load", "solve", "check_limits", "spec", "check_isometry", "distribution", "run_dynamic", "as_gate"]
    tot = collections.Counter()
    for r in rows:
        for s in stages + ["total"]:
            tot[s] += r.get(s, 0.0)
    print(f"import sakit+qiskit: {T_IMPORT:.3f} s")
    print(f"задач: {len(rows)}; суммарно {tot['total']:.2f} s")
    for s in stages:
        print(f"  {s:15s} {tot[s]:7.2f} s  {100 * tot[s] / tot['total']:5.1f} %")
    other = tot["total"] - sum(tot[s] for s in stages)
    print(f"  {'прочее':15s} {other:7.2f} s  {100 * other / tot['total']:5.1f} %")
    rows.sort(key=lambda r: -r["total"])
    print("самые долгие:")
    for r in rows[:15]:
        top = sorted(((r.get(s, 0), s) for s in stages), reverse=True)[:2]
        print(f"  {r['task']:34s} {r['total']:6.2f} s  " + ", ".join(f"{s} {v:.2f}" for v, s in top))
    if args.json:
        json.dump({"import": T_IMPORT, "rows": rows}, open(args.json, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
