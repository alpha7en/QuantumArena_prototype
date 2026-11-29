"""Пропускная способность и задержка проверки: прогретые процессы, fork на каждую отправку, очередь.

    OMP_NUM_THREADS=1 python -m judge2.bench.throughput [--kit v1|judge2] [--workers 4] [--seconds 20]

1. Отправки: эталон и все WRONG каждой из 87 задач банка (241 отправка, все наборы параметров задачи).
2. Время обслуживания: прогретый процесс (Qiskit, judge2, задачи загружены заранее) делает fork на отправку,
   дочерний процесс собирает схему участника и проверяет её, родитель ждёт. Меряем по одной, без конкуренции.
3. Модель очереди M/G/c для c = 10 проверяющих: пуассоновский поток отправок с интенсивностью lambda,
   время обслуживания — выборка из замера. Даёт p50/p95/p99 полного времени (ожидание + проверка).
4. Живой прогон: --workers процессов на этой машине, пуассоновский поток, реальная очередь.
"""
import argparse
import heapq
import json
import multiprocessing as mp
import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "bank", "tools"))

TASKS = {}
SUBS = []


def setup(kit_name):
    if kit_name == "judge2":
        from judge2 import kern, kit
        kern.warmup()
        sys.modules["sakit"] = kit
    import verify
    import yaml
    if kit_name == "judge2":
        from judge2 import kit
        verify.sakit = kit
    for d in sorted(os.listdir(verify.CORE)):
        p = os.path.join(verify.CORE, d)
        if not os.path.isdir(p):
            continue
        task = yaml.safe_load(open(os.path.join(p, "task.yaml"), encoding="utf-8"))
        ref = verify.load_module(os.path.join(p, "reference.py"), f"ref_{d}")
        chk = verify.load_module(os.path.join(p, "check.py"), f"chk_{d}")
        TASKS[d] = (task, ref, chk)
        SUBS.append((d, None))
        for name in getattr(chk, "WRONG", {}):
            SUBS.append((d, name))
    return verify


def judge(verify, d, which):
    task, ref, chk = TASKS[d]
    solve = ref.solve if which is None else chk.WRONG[which]
    try:
        if hasattr(chk, "verify"):
            ok, _ = chk.verify(solve, task, verify.sakit)
        else:
            ok = True
            for params in chk.GRID:
                ok, _ = verify.run_solution(task, chk, solve, params)
                if not ok:
                    break
    except Exception:
        ok = False
    return ok


def judge_forked(verify, d, which):
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(r)
        ok = judge(verify, d, which)
        os.write(w, b"1" if ok else b"0")
        os._exit(0)
    os.close(w)
    data = os.read(r, 1)
    os.close(r)
    os.waitpid(pid, 0)
    return data == b"1"


def service_times(verify, reps=3):
    out = []
    for d, which in SUBS:
        best = []
        for _ in range(reps):
            t = time.perf_counter()
            ok = judge_forked(verify, d, which)
            best.append(time.perf_counter() - t)
        assert ok == (which is None), (d, which, ok)
        out.append(float(np.median(best)))
    return np.array(out)


def mgc(service, lam, c=10, n=200_000, seed=0):
    rng = np.random.default_rng(seed)
    arr = np.cumsum(rng.exponential(1 / lam, n))
    svc = rng.choice(service, n)
    free = [0.0] * c
    heapq.heapify(free)
    lat = np.empty(n)
    for i in range(n):
        f = heapq.heappop(free)
        start = max(f, arr[i])
        end = start + svc[i]
        heapq.heappush(free, end)
        lat[i] = end - arr[i]
    return lat[n // 10:]


def _worker(q_in, q_out, kit_name):
    verify = setup(kit_name)
    q_out.put(("ready", 0, 0))
    while True:
        item = q_in.get()
        if item is None:
            return
        i, t_arr = item
        d, which = SUBS[i]
        judge_forked(verify, d, which)
        q_out.put(("done", i, time.perf_counter() - t_arr))


def live(kit_name, workers, lam, seconds, seed=1):
    ctx = mp.get_context("fork")
    q_in, q_out = ctx.Queue(), ctx.Queue()
    procs = [ctx.Process(target=_worker, args=(q_in, q_out, kit_name)) for _ in range(workers)]
    for p in procs:
        p.start()
    for _ in procs:
        q_out.get()
    rng = np.random.default_rng(seed)
    t0 = time.perf_counter()
    sent = 0
    t_next = t0
    while time.perf_counter() - t0 < seconds:
        now = time.perf_counter()
        if now >= t_next:
            q_in.put((int(rng.integers(len(SUBS))), time.perf_counter()))
            sent += 1
            t_next += rng.exponential(1 / lam)
        else:
            time.sleep(min(0.001, t_next - now))
    lat = []
    for _ in range(sent):
        lat.append(q_out.get()[2])
    for _ in procs:
        q_in.put(None)
    for p in procs:
        p.join()
    return np.array(lat), sent / seconds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kit", default="judge2")
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    ap.add_argument("--seconds", type=float, default=15)
    ap.add_argument("--json")
    args = ap.parse_args()
    verify = setup(args.kit)
    svc = service_times(verify)
    print(f"[{args.kit}] отправок: {len(SUBS)}; время обслуживания (fork + сборка + проверка), мс: "
          f"среднее {1000 * svc.mean():.1f}, медиана {1000 * np.median(svc):.1f}, p95 {1000 * np.percentile(svc, 95):.1f}, "
          f"p99 {1000 * np.percentile(svc, 99):.1f}, максимум {1000 * svc.max():.0f}")
    cap = 10 / svc.mean()
    print(f"предел для 10 проверяющих (10 ядер): {cap:.0f} отправок/с")
    print("| поток, отправок/с | загрузка | p50, мс | p95, мс | p99, мс |")
    print("|---|---|---|---|---|")
    res = {"service": svc.tolist(), "mgc": {}}
    for lam in (0.2, 1, 5, 11, 55, 0.5 * cap, 0.8 * cap):
        lat = mgc(svc, lam)
        res["mgc"][lam] = [float(np.percentile(lat, q)) for q in (50, 95, 99)]
        print(f"| {lam:.1f} | {lam / cap:.0%} | {1000 * np.percentile(lat, 50):.1f} | "
              f"{1000 * np.percentile(lat, 95):.1f} | {1000 * np.percentile(lat, 99):.1f} |")
    lam = 0.6 * args.workers / svc.mean()
    lat, rate = live(args.kit, args.workers, lam, args.seconds)
    print(f"живой прогон: {args.workers} процесса на {os.cpu_count()} ядрах, поток {rate:.0f}/с: "
          f"p50 {1000 * np.percentile(lat, 50):.1f} мс, p95 {1000 * np.percentile(lat, 95):.1f} мс, "
          f"p99 {1000 * np.percentile(lat, 99):.1f} мс")
    if args.json:
        json.dump(res, open(args.json, "w"))


if __name__ == "__main__":
    main()
