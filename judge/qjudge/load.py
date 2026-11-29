"""Нагрузочный прогон: очередь отправок, W прогретых процессов-исполнителей, на каждую отправку — fork.

    python -m qjudge.load --workers 10 --engine v2     # → judge/results/load_v2_w10.json

Отправки — все эталоны и все мутанты банка (≈2 400), в случайном порядке. Каждый исполнитель держит
прогретый процесс с импортированным Qiskit и банком (как в ТЗ §6.5) и для каждой отправки делает fork:
построение схемы и проверка идут в дочернем процессе, который после ответа уничтожается.
Меряется время от постановки в очередь до вердикта и чистое время обслуживания.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import random
import statistics
import time

OUT = os.path.join(os.path.dirname(__file__), "..", "results")


def _submissions():
    from . import bank as B
    from . import mutate
    subs = []
    for t in B.all_tasks():
        subs.append((t.id, None))
        src = open(os.path.join(t.folder, "reference.py"), encoding="utf-8").read()
        for i, _ in enumerate(mutate.mutants(t.id, src)):
            subs.append((t.id, i))
    return subs


def worker(qin, qout, engine, prefork=False):
    import gc
    from . import bank as B
    from . import mutate
    tasks = {t.id: t for t in B.all_tasks()}
    cache = {}
    ctx = mp.get_context("fork")
    gc.collect()
    gc.freeze()   # объекты прогретого процесса не трогает сборщик мусора в детях → меньше копирования страниц

    def child(conn, tid, mi):
        task = tasks[tid]
        try:
            if mi is None:
                solve = task.ref.solve
            else:
                if tid not in cache:
                    src = open(os.path.join(task.folder, "reference.py"), encoding="utf-8").read()
                    cache[tid] = mutate.mutants(tid, src)
                solve = mutate.load_solve(cache[tid][mi].source)
            ok, _ = B.safe(task, solve, engine=engine)
        except Exception:  # noqa: BLE001
            ok = False
        conn.send(bool(ok))
        conn.close()

    def child_wait(jobs, conn):
        tid, mi = jobs.recv()
        child(conn, tid, mi)

    def spawn():
        """Ребёнок создаётся заранее и ждёт задание: fork уходит с критического пути отправки."""
        jr, jw = ctx.Pipe(False)
        r, w = ctx.Pipe(False)
        p = ctx.Process(target=child_wait, args=(jr, w))
        p.start()
        return p, jw, r

    nxt = spawn() if prefork else None
    while True:
        item = qin.get()
        if item is None:
            if nxt:
                nxt[0].kill()
            return
        tid, mi, t_enq = item
        t0 = time.perf_counter()
        if prefork:
            p, jw, r = nxt
            jw.send((tid, mi))
        else:
            r, w = ctx.Pipe(False)
            p = ctx.Process(target=child, args=(w, tid, mi))
            p.start()
        ok = r.recv() if r.poll(30) else None
        t1 = time.perf_counter()
        qout.put((tid, mi, ok, t1 - t0, t1 - t_enq))
        p.join(1)
        if p.is_alive():
            p.kill()
        if prefork:
            nxt = spawn()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--engine", default="v2")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--prefork", action="store_true")
    a = ap.parse_args()
    subs = _submissions()
    random.Random(1).shuffle(subs)
    if a.limit:
        subs = subs[: a.limit]
    ctx = mp.get_context("fork")
    qin, qout = ctx.Queue(), ctx.Queue()
    procs = [ctx.Process(target=worker, args=(qin, qout, a.engine, a.prefork)) for _ in range(a.workers)]
    for p in procs:
        p.start()
    time.sleep(2.0)   # прогрев: импорт банка в исполнителях
    t_start = time.perf_counter()
    for tid, mi in subs:
        qin.put((tid, mi, time.perf_counter()))
    res = [qout.get() for _ in subs]
    wall = time.perf_counter() - t_start
    for _ in procs:
        qin.put(None)
    for p in procs:
        p.join()
    service = sorted(r[3] for r in res)
    sojourn = sorted(r[4] for r in res)

    def pct(v, q):
        return v[min(len(v) - 1, int(q * len(v)))]
    out = {"workers": a.workers, "engine": a.engine, "prefork": a.prefork, "submissions": len(res), "wall_s": wall,
           "throughput_per_s": len(res) / wall,
           "service_ms": {"mean": 1e3 * statistics.mean(service), "median": 1e3 * pct(service, .5),
                          "p95": 1e3 * pct(service, .95), "p99": 1e3 * pct(service, .99), "max": 1e3 * service[-1]},
           "timeouts": sum(1 for r in res if r[2] is None)}
    os.makedirs(OUT, exist_ok=True)
    json.dump(out, open(os.path.join(OUT, f"load_{a.engine}_w{a.workers}{'_prefork' if a.prefork else ''}.json"), "w"), indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    _ = sojourn


if __name__ == "__main__":
    main()
