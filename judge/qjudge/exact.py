"""Проверка больших схем без вектора состояния: два класса помимо лестничных программ (ladder_ec).

Сравнивается схема участника со схемой эталона при одних параметрах — например, при n = 200, где ни
вектор состояния (2^200), ни матрица не существуют.

1. Клиффордовы схемы (H, S, Sdg, X, Y, Z, CX, CZ, CY, SWAP, …).
   Клиффорд задаётся таблицей стабилизаторов размера O(N^2); сравнение — точное, за полиномиальное время.
   * eq_phase — равенство клиффордов (таблица не видит глобальную фазу — это ровно «с точностью до фазы»);
   * eq0_phase — равенство стабилизаторных состояний C|0…0>.

2. «Классические» схемы: перестановки (X, CX, CCX, MCX, SWAP, CSWAP) и диагональные фазы (Z, S, T, P, RZ,
   CZ, CP, CCZ, MCP). Матрица такой схемы мономиальная: |x> → e^{iφ(x)} |π(x)>. Проверка подаёт случайные
   базисные входы x (биты — строки булевой матрицы, все входы считаются одновременно, без 2^N).
   Гарантия — через степени: каждый выходной бит π(x) — многочлен над GF(2) степени не выше D, которую
   движок отслеживает по ходу схемы (CX складывает степени по max, CCX — суммирует степени управляющих).
   Ненулевой многочлен степени D отличен от нуля хотя бы на доле 2^{-D} входов, поэтому k случайных входов
   пропускают ошибку в перестановке с вероятностью не выше (1 − 2^{-D})^k. Для фаз с углами, кратными
   2π/2^m, разность фаз — многочлен над Z_{2^m}; оценка та же со степенью D_φ (вычисляется аналогично).
   Если оценка ε ≥ 1 (слишком большая степень), уровень честно отвечает «нет гарантии».
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .ir import Op, lower

CLIFFORD_NAMES = {"h", "s", "sdg", "x", "y", "z", "cx", "cz", "cy", "swap", "sx", "sxdg", "id", "iswap",
                  "ecr", "dcx"}


@dataclass
class Exact:
    applicable: bool
    ok: bool = False
    guarantee: str = ""     # exact | probabilistic | none
    eps: float = 1.0        # верхняя оценка вероятности ошибочного «равно»
    message: str = ""


# ---------------------------------------------------------------- Клиффорд

def is_clifford(qc) -> bool:
    return all(inst.operation.name in CLIFFORD_NAMES or inst.operation.name == "barrier" for inst in qc.data)


def clifford_check(user, ref, relation: str) -> Exact:
    if relation not in ("eq_phase", "eq0_phase") or not (is_clifford(user) and is_clifford(ref)):
        return Exact(False)
    from qiskit.quantum_info import Clifford, StabilizerState
    if relation == "eq_phase":
        if user.num_qubits != ref.num_qubits:
            return Exact(True, False, "exact", 0.0, "другое число кубитов")
        ok = Clifford(user) == Clifford(ref)
        return Exact(True, ok, "exact", 0.0, "" if ok else "клиффорды различаются")
    if user.num_qubits != ref.num_qubits:
        return Exact(False)
    ok = StabilizerState(user).equiv(StabilizerState(ref))
    return Exact(True, ok, "exact", 0.0, "" if ok else "состояния различаются")


# ---------------------------------------------------------------- классические схемы

def _dyadic(angle: float, max_m=8):
    """Наименьшее m, при котором угол кратен 2π/2^m (или None)."""
    for m in range(0, max_m + 1):
        k = angle / (2 * math.pi) * (1 << m)
        if abs(k - round(k)) < 1e-9:
            return m
    return None


def _ops_classical(ops):
    return all(o.kind in ("perm", "swap", "diag") for o in ops)


def simulate_bits(ops, bits: np.ndarray, phase: np.ndarray, deg: np.ndarray, pdeg: list):
    """bits: (k, N) bool; phase: (k,) float, радианы; deg: (N,) степени битов; pdeg — [степень фазы, m]."""
    for o in ops:
        if o.controls:
            on = np.ones(bits.shape[0], bool)
            for j, c in enumerate(o.controls):
                want = 1 if o.ctrl_state == -1 else (o.ctrl_state >> j) & 1
                on &= bits[:, c] if want else ~bits[:, c]
            cdeg = int(sum(deg[c] for c in o.controls))
        else:
            on = None
            cdeg = 0
        if o.kind == "perm":
            t = o.targets[0]
            bits[:, t] ^= on if on is not None else True
            deg[t] = max(deg[t], cdeg)
        elif o.kind == "swap":
            a, b = o.targets
            if on is None:
                bits[:, [a, b]] = bits[:, [b, a]]
                deg[a], deg[b] = deg[b], deg[a]
            else:
                diff = (bits[:, a] ^ bits[:, b]) & on
                bits[:, a] ^= diff
                bits[:, b] ^= diff
                deg[a] = deg[b] = max(deg[a], deg[b]) + cdeg
        elif o.kind == "diag":
            d = np.asarray(o.data)
            ang = np.angle(d)
            pat = np.zeros(bits.shape[0], dtype=np.int64)
            for j, t in enumerate(o.targets):
                pat |= bits[:, t].astype(np.int64) << j
            add = ang[pat]
            phase += np.where(on, add, 0.0) if on is not None else add
            ms = [_dyadic(a - ang[0]) for a in ang]
            m = None if any(x is None for x in ms) else max(ms)
            tdeg = cdeg + int(sum(deg[t] for t in o.targets))
            pdeg[0] = max(pdeg[0], tdeg)
            if m is None:
                pdeg[1] = None
            elif pdeg[1] is not None:
                pdeg[1] = max(pdeg[1], m)
        else:
            raise ValueError(o.kind)


def classical_check(user, ref, d_in: int, d_out: int, phase_mode: str, k: int = 256, rng=None) -> Exact:
    """Сравнить две классические схемы на k случайных базисных входах (вход на кубитах 0..d_in-1)."""
    uo, ro = lower(user), lower(ref)
    if not (_ops_classical(uo) and _ops_classical(ro)):
        return Exact(False)
    rng = rng or np.random.default_rng(2026)
    res = [(ops, N, np.zeros((k, N), bool)) for ops, N in ((uo, user.num_qubits), (ro, ref.num_qubits))]
    x = rng.integers(0, 2, size=(k, d_in)).astype(bool)
    outs = []
    max_deg, pd, m = 0, 0, 0
    for ops, N, bits in res:
        bits[:, :d_in] = x
        ph = np.zeros(k)
        deg = np.array([1] * d_in + [0] * (N - d_in), dtype=np.int64)
        pdeg = [0, 0]
        simulate_bits(ops, bits, ph, deg, pdeg)
        outs.append((bits, ph))
        max_deg = max(max_deg, int(deg[:d_out].max(initial=0)))
        pd = max(pd, pdeg[0])
        m = None if (pdeg[1] is None or m is None) else max(m, pdeg[1])
    (bu, pu), (br, pr) = outs
    if bu.shape[1] > d_out and bu[:, d_out:].any():
        j = int(np.flatnonzero(bu[:, d_out:].any(axis=1))[0])
        return Exact(True, False, "exact", 0.0, f"вспомогательные кубиты не вернулись в |0> на входе {_fmt(x[j])}")
    if (bu[:, :d_out] != br[:, :d_out]).any():
        j = int(np.flatnonzero((bu[:, :d_out] != br[:, :d_out]).any(axis=1))[0])
        return Exact(True, False, "exact", 0.0, f"неверный базисный выход на входе {_fmt(x[j])}")
    delta = np.angle(np.exp(1j * (pu - pr)))
    if phase_mode == "exact":
        bad = np.abs(delta) > 1e-7
    else:
        bad = np.abs(np.angle(np.exp(1j * (delta - delta[0])))) > 1e-7
    if bad.any():
        j = int(np.flatnonzero(bad)[0])
        return Exact(True, False, "exact", 0.0, f"неверная фаза на входе {_fmt(x[j])}")
    # оценка вероятности пропуска
    eps_perm = (1 - 2.0 ** -max_deg) ** k if max_deg > 0 else 0.0
    dphi = None if m is None else pd * max(m, 1)
    eps_phase = 1.0 if dphi is None else ((1 - 2.0 ** -dphi) ** k if dphi > 0 else 0.0)
    eps = min(1.0, eps_perm + eps_phase)
    g = "probabilistic" if eps <= 1e-3 else "none"
    return Exact(True, True, g, eps, "" if g != "none" else
                 f"ошибок не найдено, но гарантии нет: степень {max(max_deg, pd)} слишком велика")


def _fmt(row):
    return "|" + "".join("1" if b else "0" for b in row[::-1]) + ">"
