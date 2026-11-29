"""Прототип «тяжёлый счёт у пользователя, дешёвая проверка у нас».

Идея (вариант GKR для схем): пользователь (доказывающий) симулирует свою схему сам, за O(G 2^n), и присылает
короткое доказательство: по 2^k элементов конечного поля на каждый k-кубитный гейт. Сервер (проверяющий)
тратит O(G + n) операций и не хранит вектор состояния. Ложное доказательство проходит с вероятностью не больше
G*3/p (p около 2*10^9).

Арифметика. Амплитуды схем из Clifford+T (H, S, T, X, Y, Z, CX, CZ, CCX, CCZ, SWAP, CS) лежат в кольце
Z[omega, 1/sqrt2], omega = e^{i pi/4}. Кольцо отображается в поле F_p, p = 15*2^27 + 1 (BabyBear):
omega -> корень 8-й степени из единицы, sqrt2 -> omega + omega^{-1}. Схема с произвольными углами в эту
схему не помещается: это ограничение метода, а не реализации.

Протокол. A_k — вектор состояния после k-го гейта, \\tilde A_k — его мультилинейное продолжение.
Утверждение «\\tilde A_k(z) = v» сводится к утверждению про A_{k-1}: для гейта G на кубитах Q
    \\tilde A_k(z) = sum_b g_b(z_Q) * \\tilde A_{k-1}(z_{-Q}, b),   g_b(z_Q) = sum_a eq(z_Q, a) G[a, b].
Доказывающий присылает c_b = \\tilde A_{k-1}(z_{-Q}, b) для b из {0,1}^k, проверяющий сверяет сумму,
выбирает случайную точку r и переходит к утверждению \\tilde A_{k-1}(z_{-Q}, r) = sum_b eq(r, b) c_b.
В конце остаётся вход |0...0>: \\tilde A_0(z) = prod (1 - z_i) — O(n).
Случайность берётся из хэша всей переписки (эвристика Фиата–Шамира), поэтому доказательство неинтерактивное.

Сравнение с эталоном: утверждения строятся в одной случайной точке z для схемы участника U и эталона R
(или для заранее посчитанной таблицы значений эталона в секретных точках, если эталон нельзя раскрывать),
затем проверяется \\tilde A^U(z) = omega^j \\tilde A^R(z) — равенство векторов с точностью до глобальной фазы
по лемме Шварца–Зиппеля.
"""
from __future__ import annotations

import hashlib
import math
import time

import numpy as np

P = 15 * (1 << 27) + 1  # 2013265921
GEN = 31  # порождающий элемент мультипликативной группы F_p


def inv(a):
    return pow(int(a) % P, P - 2, P)


W8 = pow(GEN, (P - 1) // 8, P)  # первообразный корень 8-й степени
W8I = inv(W8)
SQ2 = (W8 + W8I) % P
ISQ2 = inv(SQ2)
I_ = W8 * W8 % P  # i
assert SQ2 * SQ2 % P == 2


def fmat(rows):
    return np.array(rows, dtype=np.int64) % P


ONE, NEG = 1, P - 1
GATES = {
    "h": fmat([[ISQ2, ISQ2], [ISQ2, (P - ISQ2) % P]]),
    "x": fmat([[0, 1], [1, 0]]),
    "y": fmat([[0, (P - I_) % P], [I_, 0]]),
    "z": fmat([[1, 0], [0, NEG]]),
    "s": fmat([[1, 0], [0, I_]]),
    "sdg": fmat([[1, 0], [0, (P - I_) % P]]),
    "t": fmat([[1, 0], [0, W8]]),
    "tdg": fmat([[1, 0], [0, W8I]]),
}


def _controlled(base, k=1):
    d = base.shape[0]
    M = np.eye(d << k, dtype=np.int64)
    # управляющие — младшие биты индекса (порядок Qiskit: qargs[0] — бит 0)
    full = (1 << k) - 1
    idx = [full | (j << k) for j in range(d)]
    M[np.ix_(idx, idx)] = base
    return M


GATES["cx"] = _controlled(GATES["x"])
GATES["cz"] = _controlled(GATES["z"])
GATES["cs"] = _controlled(GATES["s"])
GATES["ccx"] = _controlled(GATES["x"], 2)
GATES["ccz"] = _controlled(GATES["z"], 2)
GATES["swap"] = fmat([[1, 0, 0, 0], [0, 0, 1, 0], [0, 1, 0, 0], [0, 0, 0, 1]])


def circuit_ops(qc):
    """Список (имя, кубиты) или ValueError, если гейт вне точного набора."""
    qidx = {q: i for i, q in enumerate(qc.qubits)}
    out = []
    for inst in qc.data:
        name = inst.operation.name
        if name == "barrier":
            continue
        if name not in GATES:
            raise ValueError(f"гейт {name} не входит в точный набор Clifford+T")
        out.append((name, tuple(qidx[q] for q in inst.qubits)))
    return out


# ---------------------------------------------------------------- поле: вектор состояния и МЛП


def apply_gate(A, n, name, qs):
    """Новый вектор (int64 mod p) после гейта: тензорная свёртка по осям кубитов qs."""
    M = GATES[name]
    k = len(qs)
    T = A.reshape([2] * n)
    axes = [n - 1 - qs[k - 1 - a] for a in range(k)]
    T = np.moveaxis(T, axes, list(range(k))).reshape(1 << k, -1)
    out = np.zeros_like(T)
    for r in range(1 << k):
        acc = np.zeros(T.shape[1], dtype=np.int64)
        for c in range(1 << k):
            m = int(M[r, c])
            if m:
                acc = (acc + m * T[c]) % P
        out[r] = acc
    out = np.moveaxis(out.reshape([2] * n), list(range(k)), axes)
    return np.ascontiguousarray(out).reshape(-1)


def fold_except(A, n, z, keep):
    """Свернуть МЛП по всем координатам, кроме keep: вектор 2^|keep| значений (порядок как у матрицы гейта)."""
    T = A.reshape([2] * n)
    keep = list(keep)
    # оси: ось n-1-q у кубита q; сворачиваем от старших кубитов к младшим, пропуская keep
    for q in reversed(range(n)):
        if q in keep:
            continue
        # старшие несвёрнутые кубиты уже убраны; перед осью q остаются только оставленные кубиты старше q
        ax_now = sum(1 for q2 in keep if q2 > q)
        zq = int(z[q])
        a0 = np.take(T, 0, axis=ax_now)
        a1 = np.take(T, 1, axis=ax_now)
        T = (a0 * ((1 - zq) % P) + a1 * zq) % P
    # оставшиеся оси: кубиты keep по убыванию; в порядок матрицы (бит a — keep[a]) переводим явно
    k = len(keep)
    srt = sorted(keep, reverse=True)
    out = np.zeros(1 << k, dtype=np.int64)
    flat = T.reshape(-1)
    for j in range(1 << k):
        idx = 0
        for pos, q in enumerate(srt):
            bit = (j >> keep.index(q)) & 1
            idx = (idx << 1) | bit
        out[j] = flat[idx]
    return out


def eq_vec(r):
    """eq(r, b) для всех b из {0,1}^k (бит a — r[a])."""
    k = len(r)
    out = np.ones(1 << k, dtype=object)
    for b in range(1 << k):
        v = 1
        for a in range(k):
            v = v * (r[a] if (b >> a) & 1 else (1 - r[a])) % P
        out[b] = v
    return out


class Transcript:
    def __init__(self, seed: bytes):
        self.h = hashlib.blake2b(seed, digest_size=32)

    def absorb(self, vals):
        self.h.update(b"|" + b",".join(str(int(v)).encode() for v in vals))

    def challenge(self, k):
        out = []
        for i in range(k):
            h = self.h.copy()
            h.update(f"#{i}".encode())
            out.append(int.from_bytes(h.digest(), "little") % P)
        self.absorb(out)
        return out


# ---------------------------------------------------------------- доказывающий и проверяющий


def prove(qc, z, seed=b"", checkpoint=None):
    """Доказательство для «\\tilde A_G(z) = v»: (v, список сообщений по гейтам). Время O(G 2^n)."""
    ops = circuit_ops(qc)
    n = qc.num_qubits
    G = len(ops)
    cp = checkpoint or max(1, int(math.sqrt(G)))
    A = np.zeros(1 << n, dtype=np.int64)
    A[0] = 1
    checkpoints = {0: A.copy()}
    for k, (name, qs) in enumerate(ops, 1):
        A = apply_gate(A, n, name, qs)
        if k % cp == 0:
            checkpoints[k] = A.copy()
    final = A
    z = list(z)
    v = int(fold_except(final, n, z, [])[0])
    tr = Transcript(seed + repr(ops).encode())
    tr.absorb(z + [v])
    msgs = []
    seg_cache = {}
    for k in range(G, 0, -1):
        name, qs = ops[k - 1]
        # состояние A_{k-1}: из ближайшей контрольной точки
        base = (k - 1) // cp * cp
        if (k - 1) not in seg_cache:
            seg_cache.clear()
            S = checkpoints[base].copy()
            seg_cache[base] = S
            for j in range(base + 1, min(base + cp, G) + 1):
                S = apply_gate(S, n, *ops[j - 1])
                seg_cache[j] = S
        Ak1 = seg_cache[k - 1]
        c = fold_except(Ak1, n, z, qs)
        msgs.append([int(x) for x in c])
        tr.absorb(c)
        r = tr.challenge(len(qs))
        for a, q in enumerate(qs):
            z[q] = r[a]
    return v, msgs


def verify(ops, n, z, v, msgs, seed=b""):
    """Проверка доказательства: O(G 4^k + n) операций над полем, без вектора состояния."""
    z = list(z)
    tr = Transcript(seed + repr(ops).encode())
    tr.absorb(z + [v])
    claim = int(v) % P
    G = len(ops)
    if len(msgs) != G:
        return False
    for step, k in enumerate(range(G, 0, -1)):
        name, qs = ops[k - 1]
        M = GATES[name]
        c = msgs[step]
        kq = len(qs)
        if len(c) != 1 << kq:
            return False
        e = eq_vec([z[q] for q in qs])
        s = 0
        for b in range(1 << kq):
            gb = 0
            for a in range(1 << kq):
                m = int(M[a, b])
                if m:
                    gb = (gb + int(e[a]) * m) % P
            s = (s + gb * c[b]) % P
        if s != claim:
            return False
        tr.absorb(c)
        r = tr.challenge(kq)
        er = eq_vec(r)
        claim = sum(int(er[b]) * c[b] for b in range(1 << kq)) % P
        for a, q in enumerate(qs):
            z[q] = r[a]
    want = 1
    for q in range(n):
        want = want * ((1 - z[q]) % P) % P
    return claim == want


def equal_up_to_phase(qc_user, qc_ref, nonce=b"server-nonce"):
    """Сервер: случайная точка z, доказательства для обеих схем, сравнение с фазой omega^j. Возвращает dict."""
    n = max(qc_user.num_qubits, qc_ref.num_qubits)
    rng = np.random.default_rng(int.from_bytes(hashlib.blake2b(nonce, digest_size=8).digest(), "little"))
    z = [int(x) for x in rng.integers(0, P, n)]
    t = time.perf_counter()
    vu, mu = prove(qc_user, z, b"U")
    vr, mr = prove(qc_ref, z, b"R")
    t_prove = time.perf_counter() - t
    t = time.perf_counter()
    ok_u = verify(circuit_ops(qc_user), n, z, vu, mu, b"U")
    ok_r = verify(circuit_ops(qc_ref), n, z, vr, mr, b"R")
    phases = [pow(W8, j, P) for j in range(8)]
    same = any(vu == ph * vr % P for ph in phases)
    t_verify = time.perf_counter() - t
    return {"proofs_valid": ok_u and ok_r, "equal": bool(ok_u and ok_r and same), "t_prove": t_prove,
            "t_verify": t_verify, "proof_elems": sum(len(m) for m in mu + mr)}
