"""Замена bank/tools/sakit.py на ядре judge2: тот же интерфейс, другая симуляция.

Подключение в проверках банка не требует правок задач: verify.py --kit judge2 подменяет модуль sakit.
Спецификации, метрики и лимиты берутся из sakit без изменений; переписаны unitary, check_isometry,
run_dynamic и distribution.
"""
from __future__ import annotations

import os
import sys

import numpy as np

_TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bank", "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import sakit as _v1  # noqa: E402

from . import sim  # noqa: E402
from .ir import lower  # noqa: E402

# всё, что не меняется, — из sakit
for _name in dir(_v1):
    if not _name.startswith("__"):
        globals()[_name] = getattr(_v1, _name)

COL_BUDGET = 1 << 22  # не больше 4M амплитуд в одном пакете (64 МБ complex128)


def unitary(qc):
    return sim.unitary(qc)


def compare(top, W, phase, tol=1e-5):
    """Сравнение выходов (2^d_out, K) с целью W (2^d_out, K).

    global: общая для всех столбцов фаза берётся из перекрытия, затем каждый столбец должен совпасть
    поточечно. Это строже, чем проверка одного перекрытия |<W,V>| = ||W||^2: ошибка в одном столбце из
    2^20 больше не тонет в относительном допуске.
    """
    if phase == "exact":
        dev = np.abs(top - W).max() if W.size else 0.0
        return dev <= tol, float(dev)
    ov = np.vdot(W, top)
    ph = ov / abs(ov) if abs(ov) > 1e-12 else 1.0
    dev = np.abs(top - ph * W).max() if W.size else 0.0
    return dev <= tol, float(dev)


def check_isometry(qc, W, d_in, d_out, phase="global", cols=None):
    """Как sakit.check_isometry, но пакетом столбцов на ядре judge2.

    cols — номера базисных входов (по умолчанию все 2^d_in); общая фаза одна на все пакеты.
    """
    prog = qc if isinstance(qc, sim.Program) else lower(qc)
    N = prog.n
    if N < max(d_in, d_out):
        return False, f"в схеме {N} кубитов, нужно не меньше {max(d_in, d_out)}"
    W = np.asarray(W, dtype=complex)
    cols = np.arange(1 << d_in) if cols is None else np.asarray(cols)
    chunk = max(1, COL_BUDGET >> N)
    ref_phase = None
    worst = 0.0
    for s in range(0, cols.size, chunk):
        cs = cols[s: s + chunk]
        psi = sim.run_unitary(prog, sim.basis_columns(N, cs))
        top, rest = psi[: 1 << d_out], psi[1 << d_out:]
        if rest.size and np.abs(rest).max() > 1e-5:
            return False, "вспомогательные кубиты не вернулись в |0>"
        Wc = W[:, cs]
        if phase == "exact":
            ok, dev = compare(top, Wc, "exact")
        else:
            if ref_phase is None:
                ov = np.vdot(Wc, top)
                if abs(ov) < 1e-9 * max(1.0, np.vdot(Wc, Wc).real):
                    return False, "результат отличается от целевого"
                ref_phase = ov / abs(ov)
            dev = float(np.abs(top - ref_phase * Wc).max())
            ok = dev <= 1e-5
        worst = max(worst, dev)
        if not ok:
            return False, ("матрица отличается от целевой (фаза учитывается)" if phase == "exact"
                           else "результат отличается от целевого")
    return True, ""


def run_dynamic(qc, psi0=None):
    prog = lower(qc)
    if not prog.dynamic:
        psi = np.zeros((1 << prog.n, 1), dtype=complex)
        if psi0 is None:
            psi[0, 0] = 1
        else:
            psi[:, 0] = psi0
        sim.run_unitary(prog, psi)
        return [(1.0, psi[:, 0], (0,) * prog.ncl)]
    psi, cl = sim.run_branches(prog, psi0)
    w = np.einsum("ij,ij->j", psi.conj(), psi).real
    return [(float(w[j]), psi[:, j] / np.sqrt(w[j]), tuple(int(b) for b in cl[j])) for j in range(psi.shape[1])]


def distribution(qc, psi0=None):
    return sim.distribution(qc, psi0)


def apply_matrix(psi, mat, qubits, N):
    return _v1.apply_matrix(psi, mat, qubits, N)
