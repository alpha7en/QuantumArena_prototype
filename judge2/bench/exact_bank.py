"""Точные классы на банке: какие задачи проверяются без численной симуляции и до каких n.

    python -m judge2.bench.exact_bank
Для задач с GRID: на каждом размере сетки сравниваем точный вердикт (эталон против WRONG) с численным,
затем для задач с параметром n проверяем эталон против WRONG на больших n (до 1000) и меряем время.
"""
import importlib.util
import os
import sys
import time

import numpy as np
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "bank", "tools"))
from judge2 import kit  # noqa: E402

sys.modules["sakit"] = kit
from judge2 import exact  # noqa: E402
from judge2.ir import Unsupported, lower  # noqa: E402

CORE = os.path.join(ROOT, "bank", "core")


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    rows = []
    agree = disagree = 0
    for d in sorted(os.listdir(CORE)):
        p = os.path.join(CORE, d)
        if not os.path.isdir(p):
            continue
        task = yaml.safe_load(open(os.path.join(p, "task.yaml"), encoding="utf-8"))
        chk = load(os.path.join(p, "check.py"), "check")
        if not hasattr(chk, "GRID"):
            continue
        rel = task["facets"]["check"]
        if rel == "score":
            rel = task["scoring"]["relation"]
        phase = kit.RELATIONS[rel]
        ref = load(os.path.join(p, "reference.py"), "reference")
        wrong = getattr(chk, "WRONG", {})
        classes = set()
        dims = []
        for params in chk.GRID:
            W, d_in, d_out = chk.spec(**params)
            dims.append((params, d_in, d_out))
            R = lower(ref.solve(**params))
            cl = exact.classify(R, d_in)
            classes.update(cl)
            for name, fn in wrong.items():
                try:
                    U = lower(fn(**params))
                except Exception:
                    continue
                v, kind = exact.exact_equal(U, R, d_in, d_out, phase)
                if v is None:
                    continue
                num, _ = kit.check_isometry(U, W, d_in, d_out, phase)
                if v == num:
                    agree += 1
                else:
                    disagree += 1
                    print(f"  РАСХОЖДЕНИЕ {d} {params} {name}: точно {v} ({kind}), численно {num}")
        big = ""
        keys = list(chk.GRID[0])
        if keys == ["n"] and classes and len(dims) >= 2:
            (p1, a1, b1), (p2, a2, b2) = dims[0], dims[1]
            n1, n2 = p1["n"], p2["n"]
            ka, kb = (a2 - a1) / (n2 - n1), (b2 - b1) / (n2 - n1)
            res = []
            for n in (16, 32, 64, 256, 1000):
                d_in, d_out = int(round(a1 + ka * (n - n1))), int(round(b1 + kb * (n - n1)))
                try:
                    t = time.perf_counter()
                    R = lower(ref.solve(n=n))
                    t_build = time.perf_counter() - t
                    t = time.perf_counter()
                    v_ref, kind = exact.exact_equal(R, lower(ref.solve(n=n)), d_in, d_out, phase)
                    vs = []
                    for name, fn in wrong.items():
                        try:
                            vs.append(exact.exact_equal(lower(fn(n=n)), R, d_in, d_out, phase)[0])
                        except Exception:
                            vs.append("ошибка")
                    dt = time.perf_counter() - t
                except (Unsupported, Exception) as e:  # noqa: BLE001
                    res.append(f"n={n}: {type(e).__name__}")
                    break
                if v_ref is None:
                    res.append(f"n={n}: вне класса")
                    break
                res.append(f"n={n}: {kind} {1000 * dt:.0f} мс, эталон {v_ref}, WRONG {vs}")
            big = "; ".join(res)
        rows.append((d, sorted(classes), big))
        print(f"{d:34s} {','.join(sorted(classes)) or '—':28s} {big}", flush=True)
    n_cls = sum(1 for _, c, _ in rows if c)
    print(f"\nзадач с GRID: {len(rows)}, попадают хотя бы в один точный класс: {n_cls}")
    print(f"точный вердикт совпал с численным: {agree}, расхождений: {disagree}")


if __name__ == "__main__":
    main()
