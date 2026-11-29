"""Быстрые движки симуляции для проверки.

1. `run_batch` — вектор состояния сразу для B входов (тензор формы [2]*N + [B]).
   Гейты применяются срезами-представлениями numpy без построения матриц 2^N×2^N:
   * управляемый гейт трогает только половину (четверть, …) амплитуд, где управляющие кубиты равны 1;
   * X/CX/CCX/SWAP — обмен срезов без комплексного умножения;
   * диагональные гейты — умножение одного среза на фазу.
   Стоимость гейта на k управляющих — O(2^(N-k)·B), а не O(4^N), как у Operator.

2. `run_classical` — для схем из перестановок и фаз (класс «классическая обратимая логика + фазы»):
   базисный вход |x> переходит в c·|f(x)>, поэтому все 2^d входов симулируются как массив целых чисел
   и массив фаз. Стоимость O(2^d·G) целочисленных операций, памяти — O(2^d), а не O(2^N).
"""
from __future__ import annotations

import numpy as np

from .ir import Op, gate_matrix


class Unsupported(Exception):
    """Инструкция, которую движок не исполняет (измерение, условие): нужен другой движок."""


def _base_index(N: int, controls, ctrl_state):
    idx = [slice(None)] * (N + 1)
    for j, c in enumerate(controls):
        bit = 1 if ctrl_state == -1 else (ctrl_state >> j) & 1
        idx[N - 1 - c] = slice(bit, bit + 1)
    return idx


def _sl(idx, N, q, bit):
    out = list(idx)
    out[N - 1 - q] = slice(bit, bit + 1)
    return tuple(out)


def apply_op(psi: np.ndarray, op: Op, N: int, oracle_matrix=None):
    """Применить операцию к тензору psi формы [2]*N+[B] на месте (кроме общего случая, где возвращается новый)."""
    kind = op.kind
    if kind == "special":
        raise Unsupported(op.name)
    base = _base_index(N, op.controls, op.ctrl_state)
    if kind == "perm":
        t = op.targets[0]
        a, b = _sl(base, N, t, 0), _sl(base, N, t, 1)
        tmp = psi[a].copy()
        psi[a] = psi[b]
        psi[b] = tmp
        return psi
    if kind == "swap":
        q0, q1 = op.targets
        a = _sl(_sl(base, N, q0, 0), N, q1, 1)
        b = _sl(_sl(base, N, q0, 1), N, q1, 0)
        tmp = psi[a].copy()
        psi[a] = psi[b]
        psi[b] = tmp
        return psi
    if kind == "diag":
        d = op.data
        ts = op.targets
        if len(ts) == 1:
            t = ts[0]
            if d[0] != 1:
                psi[_sl(base, N, t, 0)] *= d[0]
            if d[1] != 1:
                psi[_sl(base, N, t, 1)] *= d[1]
            return psi
        for pat in range(len(d)):
            if d[pat] == 1:
                continue
            idx = base
            for j, t in enumerate(ts):
                idx = _sl(idx, N, t, (pat >> j) & 1)
            psi[tuple(idx)] *= d[pat]
        return psi
    if kind in ("u", "oracle"):
        m = op.data if kind == "u" else (oracle_matrix if oracle_matrix is not None else gate_matrix(op.data))
        ts = op.targets
        k = len(ts)
        if k == 1:
            t = ts[0]
            a, b = _sl(base, N, t, 0), _sl(base, N, t, 1)
            v0 = psi[a].copy()
            v1 = psi[b]
            psi[a] = m[0, 0] * v0 + m[0, 1] * v1
            psi[b] = m[1, 0] * v0 + m[1, 1] * v1
            return psi
        if k <= 2 and not op.controls:
            views = []
            for pat in range(1 << k):
                idx = base
                for j, t in enumerate(ts):
                    idx = _sl(idx, N, t, (pat >> j) & 1)
                views.append(tuple(idx))
            olds = [psi[v].copy() for v in views]
            for o, vo in enumerate(views):
                acc = None
                for i in range(1 << k):
                    c = m[o, i]
                    if c != 0:
                        acc = c * olds[i] if acc is None else acc + c * olds[i]
                psi[vo] = 0 if acc is None else acc
            return psi
        # общий случай: tensordot по осям целевых кубитов внутри среза управляющих
        sub = psi[tuple(base)]
        axes = [N - 1 - ts[k - 1 - a] for a in range(k)]
        mt = np.asarray(m, dtype=complex).reshape([2] * (2 * k))
        out = np.tensordot(mt, sub, axes=(list(range(k, 2 * k)), axes))
        out = np.moveaxis(out, list(range(k)), axes)
        psi[tuple(base)] = out
        return psi
    raise Unsupported(kind)


def run_batch(ops, N: int, inputs: np.ndarray, oracle_matrix=None) -> np.ndarray:
    """inputs: (2^N, B) комплексные столбцы. Возвращает (2^N, B) выходы."""
    B = inputs.shape[1]
    psi = np.array(inputs, dtype=complex, copy=True).reshape([2] * N + [B])
    for op in ops:
        psi = apply_op(psi, op, N, oracle_matrix)
    return psi.reshape(1 << N, B)


def run_classical(ops, xs: np.ndarray):
    """Базисные входы xs (массив int64) → (выходы int64, фазы complex). Только perm/swap/diag."""
    x = np.array(xs, dtype=np.int64, copy=True)
    ph = np.ones(x.shape, dtype=complex)
    for op in ops:
        if op.controls:
            cm = 0
            want = 0
            for j, c in enumerate(op.controls):
                cm |= 1 << c
                bit = 1 if op.ctrl_state == -1 else (op.ctrl_state >> j) & 1
                want |= bit << c
            on = (x & cm) == want
        else:
            on = None
        k = op.kind
        if k == "perm":
            flip = np.int64(1 << op.targets[0])
            x = np.where(on, x ^ flip, x) if on is not None else x ^ flip
        elif k == "swap":
            a, b = op.targets
            ba, bb = (x >> a) & 1, (x >> b) & 1
            diff = (ba ^ bb).astype(bool)
            if on is not None:
                diff &= on
            x = np.where(diff, x ^ ((1 << a) | (1 << b)), x)
        elif k == "diag":
            pat = np.zeros(x.shape, dtype=np.int64)
            for j, t in enumerate(op.targets):
                pat |= ((x >> t) & 1) << j
            f = op.data[pat]
            ph = ph * (np.where(on, f, 1) if on is not None else f)
        else:
            raise Unsupported(k)
    return x, ph


# ---------------------------------------------------------------- большие схемы: Qiskit Aer

AER_FROM = 16   # с этого числа кубитов Aer (C++, слияние гейтов) быстрее numpy; ниже — накладные расходы Aer ~2 мс


def run_aer(qc, inputs: np.ndarray, threads: int = 1) -> np.ndarray:
    """Те же входы-столбцы через Qiskit Aer. threads=1: каждый поток проверки — один процесс, без борьбы за ядра."""
    from qiskit import QuantumCircuit
    from qiskit_aer import AerSimulator
    import qiskit_aer.library  # noqa: F401 — регистрирует set_statevector/save_statevector

    N = qc.num_qubits
    circs = []
    for j in range(inputs.shape[1]):
        c = QuantumCircuit(N)
        c.set_statevector(inputs[:, j])
        c.compose(qc, inplace=True)
        c.save_statevector()
        circs.append(c)
    res = AerSimulator(method="statevector", max_parallel_threads=threads).run(circs).result()
    return np.stack([np.asarray(res.get_statevector(j)) for j in range(len(circs))], axis=1)


def aer_available() -> bool:
    try:
        import qiskit_aer  # noqa: F401
        return True
    except ImportError:
        return False
