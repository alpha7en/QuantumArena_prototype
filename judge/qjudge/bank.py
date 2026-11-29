"""Загрузка банка задач и прогон одной задачи любым движком.

    python -m qjudge.bank                    # все задачи, движок v2, сравнение с v1 по вердиктам и времени
    python -m qjudge.bank SA-005 --tests full
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import time

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TOOLS = os.path.join(ROOT, "bank", "tools")
CORE = os.path.join(ROOT, "bank", "core")
sys.path.insert(0, TOOLS)
import sakit  # noqa: E402

from . import fastkit  # noqa: E402
from .check import check_isometry  # noqa: E402


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Task:
    def __init__(self, folder):
        self.folder = folder
        self.card = yaml.safe_load(open(os.path.join(folder, "task.yaml"), encoding="utf-8"))
        self.id = self.card["id"]
        tag = os.path.basename(folder).replace("-", "_")
        self.ref = load_module(os.path.join(folder, "reference.py"), f"ref_{tag}")
        self.check = load_module(os.path.join(folder, "check.py"), f"chk_{tag}")
        self.custom = hasattr(self.check, "verify")
        self.wrong = dict(getattr(self.check, "WRONG", {}))

    @property
    def relation(self):
        rel = self.card["facets"]["check"]
        if rel == "score":
            rel = self.card["scoring"]["relation"]
        return rel

    @property
    def grid(self):
        return list(getattr(self.check, "GRID", [{}]))


def all_tasks(pick=None):
    out = []
    for d in sorted(os.listdir(CORE)):
        p = os.path.join(CORE, d)
        if os.path.isdir(p) and (not pick or any(x in d for x in pick)):
            out.append(Task(p))
    return out


def judge(task: Task, solve, engine="v2", tests="random2", grid=None, specs=None):
    """(ok, сообщение). engine: v1 (sakit как в verify.py) | v2."""
    kit = sakit if engine == "v1" else fastkit
    if task.custom:
        if engine == "v2":
            fastkit.TESTS = tests
        return task.check.verify(solve, task.card, kit)
    for i, params in enumerate(grid if grid is not None else task.grid):
        qc = solve(**params)
        ok, msg = sakit.check_limits(qc, task.card, params)
        if not ok:
            return False, f"{params}: {msg}"
        W, d_in, d_out = specs[i] if specs else task.check.spec(**params)
        phase = sakit.RELATIONS[task.relation]
        if engine == "v1":
            ok, msg = sakit.check_isometry(qc, W, d_in, d_out, phase)
        else:
            r = check_isometry(qc, W, d_in, d_out, phase, tests)
            ok, msg = r.ok, r.message
        if not ok:
            return False, f"{params}: {msg}"
    return True, ""


def safe(task, solve, **kw):
    try:
        return judge(task, solve, **kw)
    except Exception as e:  # noqa: BLE001 — исключение в решении = отказ
        return False, f"исключение: {type(e).__name__}: {e}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pick", nargs="*")
    ap.add_argument("--tests", default="random2")
    a = ap.parse_args()
    tot = {"v1": 0.0, "v2": 0.0}
    bad = 0
    for t in all_tasks(a.pick):
        row = {}
        for eng in ("v1", "v2"):
            t0 = time.perf_counter()
            verdicts = [safe(t, t.ref.solve, engine=eng, tests=a.tests)[0]]
            verdicts += [safe(t, fn, engine=eng, tests=a.tests)[0] for fn in t.wrong.values()]
            row[eng] = (verdicts, time.perf_counter() - t0)
            tot[eng] += row[eng][1]
        agree = row["v1"][0] == row["v2"][0]
        ok = row["v2"][0][0] and not any(row["v2"][0][1:])
        bad += (not agree) or (not ok)
        print(f"{'OK ' if agree and ok else 'BAD'} {t.id} {'custom' if t.custom else t.relation:13s} "
              f"v1 {row['v1'][1]*1e3:8.1f} мс  v2 {row['v2'][1]*1e3:8.1f} мс  {row['v2'][0]}")
    print(f"\nвсего: v1 {tot['v1']:.2f} с, v2 {tot['v2']:.2f} с; расхождений/ошибок: {bad}")


if __name__ == "__main__":
    main()
