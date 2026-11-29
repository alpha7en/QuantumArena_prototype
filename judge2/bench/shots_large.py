"""Где одного случайного входа мало: малые ошибки в многократно управляемых гейтах при большом d.

    OMP_NUM_THREADS=1 python -m judge2.bench.shots_large
Эталон — фазовый оракул на d кубитах с m помеченными строками (MCP(pi) на каждой). Неверное решение —
тот же оракул, где угол одного MCP сдвинут на delta. Сравниваем запас (максимальное отклонение амплитуды)
у 1 и 4 случайных плотных входов и у входов-активаторов (обратный прогон эталона).
"""
import math

import numpy as np
from qiskit import QuantumCircuit

from judge2 import shots
from judge2.ir import lower


def oracle(d, marks, bad=None, delta=0.0):
    qc = QuantumCircuit(d)
    for j, x in enumerate(marks):
        flips = [q for q in range(d) if not (x >> q) & 1]
        for q in flips:
            qc.x(q)
        qc.mcp(math.pi + (delta if j == bad else 0.0), list(range(d - 1)), d - 1)
        for q in flips:
            qc.x(q)
    return qc


class Inst:
    pass


def main():
    rng = np.random.default_rng(0)
    print("| d | delta | 1 случайный | 4 случайных | активаторы (сколько) | ловит 1 случайный | ловят активаторы |")
    print("|---|---|---|---|---|---|---|")
    for d in (8, 12, 16, 20):
        marks = [int(x) for x in rng.choice(1 << d, 6, replace=False)]
        ref = oracle(d, marks)
        for delta in (1e-2, 1e-3):
            bad = oracle(d, marks, bad=3, delta=delta)
            inst = Inst()
            inst.d_in = inst.d_out = d
            inst.phase = "global"
            inst.ref = ref
            pr, pb = lower(ref), lower(bad)
            res = []
            for S in (shots.haar(d, 1, rng), shots.haar(d, 4, rng), shots.activation_inputs(ref, d, rng)):
                E = shots.outputs(pr, S)
                O = shots.outputs(pb, S)
                ov = np.vdot(E, O)
                dev = float(np.abs(O - ov / abs(ov) * E).max())
                res.append((dev, S.shape[1]))
            print(f"| {d} | {delta:g} | {res[0][0]:.1e} | {res[1][0]:.1e} | {res[2][0]:.1e} ({res[2][1]}) | "
                  f"{'да' if res[0][0] > shots.TOL else 'нет'} | {'да' if res[2][0] > shots.TOL else 'нет'} |",
                  flush=True)


if __name__ == "__main__":
    main()
