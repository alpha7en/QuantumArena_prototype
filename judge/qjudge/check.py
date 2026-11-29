"""Проверка отношений эквивалентности на конечном наборе тестов.

Отношения — как в ladder_ec и sakit: схема C на N кубитах сравнивается со спецификацией-изометрией
W: C^{2^d_in} → C^{2^d_out}. Вход подаётся на кубиты 0..d_in-1, остальные в |0>; на выходе кубиты
d_out..N-1 обязаны вернуться в |0>.

Набор тестов («шоты» в терминах команды) — это список входных векторов на d_in кубитах. Все тесты одного
набора проверяются ОДНОЙ общей фазой λ: C·e(ψ_j) = λ·e(W ψ_j) для всех j. Поэтому относительные фазы
между входами (CX вместо CZ) тоже ловятся.

Главный факт, на котором держится v2 (см. docs/JUDGE_V2.md): если ψ выбран случайно с непрерывным
распределением, то из C·e(ψ) = λ·e(Wψ) с вероятностью 1 следует C·e(·) = λ·e(W·) на всём пространстве.
Один случайный вход полностью заменяет 2^d_in базисных, а два — дают запас по численной устойчивости.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import sim
from .ir import is_classical, lower

ATOL = 1e-6


@dataclass
class Result:
    ok: bool
    reason: str = ""        # state | phase | ancilla | qubits | ""
    case: int = -1          # номер проваленного теста
    message: str = ""


def embed(cols: np.ndarray, d: int, N: int) -> np.ndarray:
    """(2^d, B) → (2^N, B): остальные кубиты в |0>."""
    out = np.zeros((1 << N, cols.shape[1]), dtype=complex)
    out[: 1 << d, :] = cols
    return out


def random_inputs(d: int, r: int, rng) -> np.ndarray:
    v = rng.normal(size=(1 << d, r)) + 1j * rng.normal(size=(1 << d, r))
    return v / np.linalg.norm(v, axis=0, keepdims=True)


def compare(out_full: np.ndarray, expected_top: np.ndarray, d_out: int, phase: str, atol=ATOL) -> Result:
    """out_full: (2^N, B) выход схемы; expected_top: (2^d_out, B) = W·ψ."""
    top, rest = out_full[: 1 << d_out, :], out_full[1 << d_out:, :]
    if rest.size:
        leak = np.linalg.norm(rest, axis=0)
        bad = np.flatnonzero(leak > 1e-5)
        if bad.size:
            return Result(False, "ancilla", int(bad[0]), "вспомогательные кубиты не вернулись в |0>")
    if phase == "exact":
        diff = np.linalg.norm(top - expected_top, axis=0)
        bad = np.flatnonzero(diff > 1e-5)
        if bad.size:
            return Result(False, "state", int(bad[0]), "результат отличается от целевого (фаза учитывается)")
        return Result(True)
    # общая фаза для всего набора
    ov = np.vdot(expected_top.reshape(-1), top.reshape(-1))
    nrm = float(np.vdot(expected_top.reshape(-1), expected_top.reshape(-1)).real)
    if nrm < 1e-30:
        return Result(False, "state", 0, "пустая спецификация")
    lam = ov / nrm
    if abs(abs(lam) - 1) > 1e-5:
        # проверим по отдельности: если каждый столбец совпадает со своей фазой, ошибка в относительной фазе
        per = np.abs(np.sum(np.conj(expected_top) * top, axis=0)) / np.maximum(
            np.sum(np.abs(expected_top) ** 2, axis=0), 1e-30)
        if np.all(np.abs(per - 1) < 1e-5):
            return Result(False, "phase", 0, "каждый тест верен по отдельности, но фазы между ними расходятся")
        bad = np.flatnonzero(np.abs(per - 1) > 1e-5)
        return Result(False, "state", int(bad[0]) if bad.size else 0, "результат отличается от целевого")
    diff = np.linalg.norm(top - lam * expected_top, axis=0)
    bad = np.flatnonzero(diff > 1e-5)
    if bad.size:
        return Result(False, "phase" if np.all(np.abs(np.abs(np.sum(np.conj(expected_top) * top, axis=0))
                                                        - np.sum(np.abs(expected_top) ** 2, axis=0)) < 1e-5)
                      else "state", int(bad[0]), "результат отличается от целевого")
    return Result(True)


def check_isometry(qc, W, d_in, d_out, phase="global", tests="random2", rng=None, ops=None) -> Result:
    """Проверить схему на наборе тестов.

    tests:
      * "full"     — все 2^d_in базисных входа (полная проверка, как в sakit);
      * "randomK"  — K случайных входов (K=1,2,…), одна общая фаза;
      * ndarray    — явный набор входов (2^d_in, B), например составленный алгоритмом из tests.py.
    """
    N = qc.num_qubits
    if N < max(d_in, d_out):
        return Result(False, "qubits", -1, f"в схеме {N} кубитов, нужно не меньше {max(d_in, d_out)}")
    if ops is None:
        ops = lower(qc)
    W = np.asarray(W, dtype=complex)
    if isinstance(tests, str) and tests == "full":
        if is_classical(ops) and N <= 62:
            return _check_classical_full(ops, N, W, d_in, d_out, phase)
        X = np.eye(1 << d_in, dtype=complex)
    elif isinstance(tests, str) and tests.startswith("random"):
        k = int(tests[6:] or 1)
        rng = rng or np.random.default_rng(12345)
        X = random_inputs(d_in, k, rng)
    else:
        X = np.asarray(tests, dtype=complex)
    if N >= sim.AER_FROM and sim.aer_available() and not any(o.kind == "special" for o in ops):
        out = sim.run_aer(qc, embed(X, d_in, N))
    else:
        out = sim.run_batch(ops, N, embed(X, d_in, N))
    return compare(out, W @ X, d_out, phase)


def _check_classical_full(ops, N, W, d_in, d_out, phase) -> Result:
    """Полная проверка мономиальной схемы без 2^N векторов: только целые числа и фазы."""
    xs = np.arange(1 << d_in, dtype=np.int64)
    ys, ph = sim.run_classical(ops, xs)
    if N > d_out:
        bad = np.flatnonzero(ys >> d_out)
        if bad.size:
            return Result(False, "ancilla", int(bad[0]), "вспомогательные кубиты не вернулись в |0>")
    # W должна быть мономиальной на этих столбцах: W[ys, xs] — ожидаемая фаза
    exp = W[ys, xs]
    col_norm = np.sum(np.abs(W) ** 2, axis=0)
    if np.any(np.abs(np.abs(exp) ** 2 - col_norm) > 1e-6):
        bad = np.flatnonzero(np.abs(np.abs(exp) ** 2 - col_norm) > 1e-6)
        return Result(False, "state", int(bad[0]), "результат отличается от целевого")
    if phase == "exact":
        bad = np.flatnonzero(np.abs(ph - exp) > 1e-6)
        if bad.size:
            return Result(False, "state", int(bad[0]), "результат отличается от целевого (фаза учитывается)")
        return Result(True)
    rel = ph / exp
    bad = np.flatnonzero(np.abs(rel - rel[0]) > 1e-6)
    if bad.size:
        return Result(False, "phase", int(bad[0]), "каждый тест верен по отдельности, но фазы между ними расходятся")
    return Result(True)
