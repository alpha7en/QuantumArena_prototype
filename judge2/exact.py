"""Точные проверки для классов схем, где численная проверка на сетке размеров не нужна.

Каждая проверка сравнивает схему участника U с эталонной схемой R (reference.solve) и возвращает
  True / False — вердикт с гарантией exact;
  None        — класс не подходит (тогда работает численная проверка).

Классы:
  clifford   — все гейты клиффордовы. Таблица стабилизаторов (stim), любое n, точность до глобальной фазы.
               Изометрии с вспомогательными кубитами сравниваются через состояние Чоя: половина пар Белла
               на входных кубитах, вспомогательные в |0>.
  monomial   — перестановки базиса с фазами (X, CX, MCX, SWAP, Fredkin, Z, S, T, CZ, MCZ, MCP, оракулы-
               перестановки). Полный перебор всех 2^d_in базисных входов целочисленными операциями:
               это полная проверка, а не выборка; до d_in около 24.
  phasepoly  — аффинные перестановки (X, CX, SWAP) и диагональные гейты с двоично-рациональными фазами
               (Z, S, T, CZ, CS, CCZ, MCZ, P(pi*m/2^k)). Символьно: каждый провод — аффинная форма над F_2,
               фаза — многочлен над Z_{2^{K+1}} в мультилинейном базисе. Любое n, полиномиальное время.
"""
from __future__ import annotations

import cmath
import math
from functools import lru_cache

import numpy as np

from .ir import Program

# ---------------------------------------------------------------- общие утилиты


def _qubits(o):
    if o[0] in ("u", "d", "p"):
        return tuple(o[1])
    if o[0] == "c":
        return tuple(o[1]) + _qubits(o[3])
    return ()


def _remap(o, mp):
    k = o[0]
    if k in ("u", "d"):
        return (k, tuple(mp[q] for q in o[1]), o[2])
    if k == "p":
        return ("p", tuple(mp[q] for q in o[1]), o[2], o[3])
    if k == "c":
        return ("c", tuple(mp[q] for q in o[1]), o[2], _remap(o[3], mp))
    raise ValueError(k)


def local_matrix(o):
    """(кубиты по возрастанию, матрица операции на них)."""
    from . import sim
    qs = tuple(sorted(set(_qubits(o))))
    mp = {q: i for i, q in enumerate(qs)}
    prog = Program(len(qs), 0, [_remap(o, mp)], 0.0)
    return qs, sim.run_unitary_np(prog, sim.basis_columns(len(qs), range(1 << len(qs))))


def _unitary_only(prog):
    return not any(o[0] in ("m", "r", "if") for o in prog.ops)


# ---------------------------------------------------------------- Клиффорд (stim)

_TAB_CACHE: dict = {}


def _tableau(M):
    import stim
    key = np.round(M, 9).tobytes()
    if key in _TAB_CACHE:
        return _TAB_CACHE[key]
    try:
        t = stim.Tableau.from_unitary_matrix(M, endian="little")
        # stim подбирает ближайшую таблицу и не всегда отказывает на неклиффордовой матрице: сверяем
        V = t.to_unitary_matrix(endian="little")
        ov = np.vdot(V, M)
        if abs(ov) < 1e-9 or not np.allclose(M, V * (ov / abs(ov)), atol=1e-8):
            t = None
    except Exception:
        t = None
    if len(_TAB_CACHE) < 4096:
        _TAB_CACHE[key] = t
    return t


def to_tableau_ops(prog):
    """Список (tableau, кубиты) или None, если есть неклиффордов гейт или схема динамическая."""
    if not _unitary_only(prog):
        return None
    out = []
    for o in prog.ops:
        if o[0] == "m":
            return None
        qs = _qubits(o)
        if len(set(qs)) > 3:
            return None
        qs, M = local_matrix(o)
        t = _tableau(M)
        if t is None:
            return None
        out.append((t, list(qs)))
    return out


def clifford_state(tops, n_total, d_in, extra=0):
    import stim
    s = stim.TableauSimulator()
    N = n_total
    s.set_num_qubits(N + d_in + extra)
    for i in range(d_in):
        s.h(N + i)
        s.cx(N + i, i)
    for t, qs in tops:
        s.do_tableau(t, qs)
    return s.canonical_stabilizers()


def clifford_equal(U: Program, R: Program, d_in: int, d_out: int):
    """U ~ R на входах d_in (вспомогательные в |0>) с точностью до глобальной фазы; None — не Клиффорд."""
    tu, tr = to_tableau_ops(U), to_tableau_ops(R)
    if tu is None or tr is None:
        return None
    N = max(U.n, R.n)
    return clifford_state(tu, N, d_in) == clifford_state(tr, N, d_in)


# ---------------------------------------------------------------- мономиальные схемы: полный перебор


def _monomial_parts(o):
    """Операция -> ("p", qs, perm, phase) / ("d", qs, diag) / ("c", ...) или None, если не мономиальна."""
    k = o[0]
    if k == "p" or k == "d":
        return o
    if k == "u":
        qs = o[1]
        M = np.asarray(o[2])
        nz = np.abs(M) > 1e-12
        if (nz.sum(axis=0) == 1).all() and (nz.sum(axis=1) == 1).all():
            perm = nz.argmax(axis=0)
            return ("p", qs, perm.astype(np.int64), M[perm, np.arange(M.shape[0])])
        return None
    if k == "c":
        inner = _monomial_parts(o[3])
        return None if inner is None else ("c", o[1], o[2], inner)
    return None


def _gather(v, qs):
    sub = np.zeros_like(v)
    for a, q in enumerate(qs):
        sub |= ((v >> q) & 1) << a
    return sub


def _scatter(v, qs, sub):
    mask = 0
    for q in qs:
        mask |= 1 << q
    out = v & ~np.int64(mask)
    for a, q in enumerate(qs):
        out |= ((sub >> a) & 1) << q
    return out


def _mono_apply(o, v, ph):
    k = o[0]
    if k == "p":
        qs, perm, phase = o[1], np.asarray(o[2]), np.asarray(o[3])
        if len(qs) == 1 and perm[0] == 1 and phase[0] == 1 and phase[1] == 1:
            return v ^ np.int64(1 << qs[0]), ph
        sub = _gather(v, qs)
        return _scatter(v, qs, perm[sub]), ph * phase[sub]
    if k == "d":
        qs, d = o[1], np.asarray(o[2])
        if len(qs) >= 1 and np.all(d[:-1] == 1):
            mask = 0
            for q in qs:
                mask |= 1 << q
            return v, np.where((v & mask) == mask, ph * d[-1], ph)
        return v, ph * d[_gather(v, qs)]
    if k == "c":
        ctrls, state, inner = o[1], o[2], o[3]
        cm = cv = 0
        for i, c in enumerate(ctrls):
            cm |= 1 << c
            cv |= ((state >> i) & 1) << c
        cond = (v & cm) == cv
        if inner[0] == "p" and len(inner[1]) == 1 and inner[2][0] == 1 and np.all(np.asarray(inner[3]) == 1):
            return v ^ (cond.astype(np.int64) << inner[1][0]), ph
        v2, ph2 = _mono_apply(inner, v, ph)
        return np.where(cond, v2, v), np.where(cond, ph2, ph)
    raise ValueError(k)


def monomial_table(prog: Program, d_in: int, limit=1 << 24):
    """(образы f(x), фазы) для всех x < 2^d_in или None, если схема не мономиальна."""
    if not _unitary_only(prog) or (1 << d_in) > limit:
        return None
    parts = []
    for o in prog.ops:
        if o[0] == "m":
            return None
        p = _monomial_parts(o)
        if p is None:
            return None
        parts.append(p)
    v = np.arange(1 << d_in, dtype=np.int64)
    ph = np.ones(1 << d_in, dtype=complex)
    for p in parts:
        v, ph = _mono_apply(p, v, ph)
    if prog.phase:
        ph = ph * cmath.exp(1j * prog.phase)
    return v, ph


def monomial_equal(U: Program, R: Program, d_in: int, d_out: int, phase="global", tol=1e-9):
    a, b = monomial_table(U, d_in), monomial_table(R, d_in)
    if a is None or b is None:
        return None
    if not np.array_equal(a[0], b[0]):
        return False
    ratio = a[1] / b[1]
    if phase == "exact":
        return bool(np.abs(ratio - 1).max() < tol)
    return bool(np.abs(ratio - ratio[0]).max() < tol)


def monomial_against_spec(U: Program, f, theta, d_in, phase="global", tol=1e-9):
    """Сравнить мономиальную схему с заданием |x> -> e^{i theta(x)} |f(x)> (массивы длины 2^d_in)."""
    a = monomial_table(U, d_in)
    if a is None:
        return None
    if not np.array_equal(a[0], np.asarray(f)):
        return False
    ratio = a[1] * np.exp(-1j * np.asarray(theta))
    if phase == "exact":
        return bool(np.abs(ratio - 1).max() < tol)
    return bool(np.abs(ratio - ratio[0]).max() < tol)


# ---------------------------------------------------------------- фазовые многочлены (символьно)

K = 16  # фазы в единицах pi / 2^K (до P(pi/65536)); модуль 2^(K+1) соответствует 2*pi
MOD = 1 << (K + 1)


def _dyadic(theta, tol=1e-6):
    """theta = pi * m / 2^K с целым m (с точностью до 1e-6 единицы), иначе None."""
    m = theta / math.pi * (1 << K)
    r = round(m)
    return (r % MOD) if abs(m - r) < tol else None


@lru_cache(maxsize=4096)
def _parity_poly(mask, const, mod):
    """Целочисленный многочлен для c xor (xor_{i in mask} x_i) по модулю mod: {моном(битмаска): коэф}."""
    vars_ = [i for i in range(mask.bit_length()) if (mask >> i) & 1]
    poly = {}
    maxdeg = max(1, mod.bit_length())  # (-2)^(t-1) = 0 mod 2^j при t-1 >= j
    from itertools import combinations
    if sum(math.comb(len(vars_), t) for t in range(1, min(len(vars_), maxdeg) + 1)) > 200_000:
        raise OverflowError
    for t in range(1, min(len(vars_), maxdeg) + 1):
        coef = (-2) ** (t - 1) % mod
        if coef == 0:
            break
        for T in combinations(vars_, t):
            m = 0
            for i in T:
                m |= 1 << i
            poly[m] = (poly.get(m, 0) + coef) % mod
    if const:
        poly = {m: (-c) % mod for m, c in poly.items()}
        poly[0] = (poly.get(0, 0) + 1) % mod
    return tuple(sorted((m, c) for m, c in poly.items() if c))


def _mul(p, q, mod, cap):
    out = {}
    for ma, ca in p.items():
        for mb, cb in q.items():
            m = ma | mb
            out[m] = (out.get(m, 0) + ca * cb) % mod
            if len(out) > cap:
                raise OverflowError
    return {m: c for m, c in out.items() if c}


class PhasePoly:
    """Состояние символьной симуляции.

    Провода — аффинные формы над F_2: (маска входных переменных, константа).
    Фаза — сумма по чётностям: {маска y: c_y}, f(x) = c_0 + sum_y c_y * (y . x mod 2), единица pi/2^K.
    Произведение k проводов раскладывается в чётности: prod y_i = 2^{1-k} sum_T (-1)^{|T|-1} xor_T y_i,
    поэтому коэффициенты хранятся в более мелких единицах pi/2^(K+EXTRA).
    """

    def __init__(self, n, d_in):
        self.forms = [(1 << q, 0) if q < d_in else (0, 0) for q in range(n)]
        self.terms = {}  # маска чётности -> коэффициент (единица pi/2^KF), маска 0 — константа

    def add_parity(self, mask, const, c):
        c %= MODF
        if not c:
            return
        if const:  # theta * (1 xor p) = theta - theta * p
            self.terms[0] = (self.terms.get(0, 0) + c) % MODF
            c = (-c) % MODF
        if mask == 0:  # чётность пустого множества: константа (уже учтена выше) или ноль
            return
        self.terms[mask] = (self.terms.get(mask, 0) + c) % MODF
        if not self.terms[mask]:
            del self.terms[mask]

    def add_term(self, qs, m, cap):
        """Фаза pi*m/2^K при всех проводах qs равных 1."""
        k = len(qs)
        if k - 1 > EXTRA:
            raise OverflowError
        if (1 << k) > cap:
            raise OverflowError
        base = (m << EXTRA) >> (k - 1)  # m * 2^EXTRA / 2^(k-1), делится нацело
        from itertools import combinations
        for t in range(1, k + 1):
            sign = 1 if t % 2 else -1
            for T in combinations(qs, t):
                mask = const = 0
                for q in T:
                    mq, cq = self.forms[q]
                    mask ^= mq
                    const ^= cq
                self.add_parity(mask, const, sign * base)


EXTRA = 10  # до 11 кубитов в одном диагональном гейте (MCZ с 10 управляющими)
KF = K + EXTRA
MODF = 1 << (KF + 1)


def _residual_is_const(diff, cap=200_000):
    """Сумма sum_y d_y * l_y(x) по модулю 2*pi постоянна? Мономиальное разложение (единственно)."""
    poly = {}
    for mask, c in diff.items():
        if mask == 0:
            continue
        v = (c & -c).bit_length() - 1
        mod = MODF >> v
        for mono, cc in _parity_poly(mask, 0, mod):
            poly[mono] = (poly.get(mono, 0) + cc * c) % MODF
            if len(poly) > cap:
                raise OverflowError
    return all(c == 0 for mono, c in poly.items() if mono != 0)


def _diag_terms(qs, diag):
    """Диагональ на кубитах qs -> список (подмножество кубитов, m) по формуле Мёбиуса; None — фазы не двоичные."""
    k = len(qs)
    th = []
    for j in range(1 << k):
        z = diag[j]
        if abs(abs(z) - 1) > 1e-9:
            return None
        m = _dyadic(cmath.phase(z))
        if m is None:
            return None
        th.append(m)
    out = []
    for S in range(1 << k):
        a = 0
        T = S
        while True:
            sign = -1 if (bin(S).count("1") - bin(T).count("1")) % 2 else 1
            a += sign * th[T]
            if T == 0:
                break
            T = (T - 1) & S
        a %= MOD
        if a:
            out.append(([qs[i] for i in range(k) if (S >> i) & 1], a))
    return out


def phasepoly(prog: Program, d_in: int, cap=200_000):
    """PhasePoly схемы или None, если гейт вне класса (или многочлен разросся сверх cap)."""
    if not _unitary_only(prog):
        return None
    st = PhasePoly(prog.n, d_in)
    try:
        for o in prog.ops:
            if not _pp_apply(st, o, cap):
                return None
    except OverflowError:
        return None
    g = _dyadic(prog.phase) if prog.phase else 0
    if g is None:
        return None
    if g:
        st.terms[0] = (st.terms.get(0, 0) + (g << EXTRA)) % MODF
    return st


def _pp_apply(st, o, cap):
    k = o[0]
    if k == "d":
        terms = _diag_terms(o[1], o[2])
        if terms is None:
            return False
        for qs, m in terms:
            if not qs:
                st.terms[0] = (st.terms.get(0, 0) + (m << EXTRA)) % MODF
            else:
                st.add_term(qs, m, cap)
        return True
    if k == "p":
        qs, perm, ph = o[1], list(o[2]), np.asarray(o[3])
        if len(qs) == 1 and perm == [1, 0]:
            if not (np.allclose(ph, 1)):
                # X с фазами: сначала диагональ по входу, затем X
                if not _pp_apply(st, ("d", qs, ph), cap):
                    return False
            mask, c = st.forms[qs[0]]
            st.forms[qs[0]] = (mask, c ^ 1)
            return True
        if len(qs) == 2 and perm == [0, 2, 1, 3] and np.allclose(ph, 1):  # SWAP
            a, b = qs
            st.forms[a], st.forms[b] = st.forms[b], st.forms[a]
            return True
        return False
    if k == "c":
        ctrls, state, inner = o[1], o[2], o[3]
        if inner[0] == "p" and len(inner[1]) == 1 and list(inner[2]) == [1, 0] and np.allclose(inner[3], 1) \
                and len(ctrls) == 1:
            c, t = ctrls[0], inner[1][0]
            mc, cc = st.forms[c]
            if not (state & 1):
                cc ^= 1
            mt, ct = st.forms[t]
            st.forms[t] = (mt ^ mc, ct ^ cc)
            return True
        if inner[0] == "d":
            # управляемая диагональ — тоже диагональ на объединении кубитов
            qs = tuple(ctrls) + tuple(inner[1])
            kc = len(ctrls)
            ki = len(inner[1])
            d = np.ones(1 << (kc + ki), dtype=complex)
            for j in range(1 << (kc + ki)):
                if (j & ((1 << kc) - 1)) == state:
                    d[j] = inner[2][j >> kc]
            return _pp_apply(st, ("d", qs, d), cap)
        return False
    if k == "u":
        qs, M = o[1], np.asarray(o[2])
        if np.allclose(M, np.diag(np.diag(M))):
            return _pp_apply(st, ("d", qs, np.diag(M)), cap)
        p = _monomial_parts(o)
        if p is not None and p[0] == "p":
            return _pp_apply(st, p, cap)
        return False
    return False


def phasepoly_equal(U: Program, R: Program, d_in: int, d_out: int, phase="global"):
    a, b = phasepoly(U, d_in), phasepoly(R, d_in)
    if a is None or b is None:
        return None
    n = max(U.n, R.n)
    fa = a.forms + [(0, 0)] * (n - U.n)
    fb = b.forms + [(0, 0)] * (n - R.n)
    if fa != fb:
        return False
    diff = {m: (a.terms.get(m, 0) - b.terms.get(m, 0)) % MODF for m in set(a.terms) | set(b.terms)}
    diff = {m: c for m, c in diff.items() if c}
    if phase == "exact" and diff.get(0):
        # константа могла уйти в чётности через тривиальные соотношения; проверяем точно ниже
        pass
    nonconst = {m: c for m, c in diff.items() if m}
    if nonconst:
        try:
            if not _residual_is_const(nonconst):
                return False
        except OverflowError:
            return None
        if phase == "exact":
            return None  # равны с точностью до фазы; точную фазу при тривиальных соотношениях не выводим
        return True
    if phase == "exact":
        return not diff.get(0)
    return True


# ---------------------------------------------------------------- диспетчер


def classify(prog: Program, d_in: int):
    """Классы, в которые попадает схема (для отчёта и выбора проверки)."""
    out = []
    if phasepoly(prog, d_in, cap=20_000) is not None:
        out.append("phasepoly")
    if all(_monomial_parts(o) is not None for o in prog.ops if o[0] != "m") and _unitary_only(prog):
        out.append("monomial")
    if to_tableau_ops(prog) is not None:
        out.append("clifford")
    return out


def exact_equal(U: Program, R: Program, d_in: int, d_out: int, phase="global"):
    """Первая подходящая точная проверка: (вердикт, класс) или (None, None)."""
    r = phasepoly_equal(U, R, d_in, d_out, phase)
    if r is not None:
        return r, "phasepoly"
    if phase != "exact":
        r = clifford_equal(U, R, d_in, d_out)
        if r is not None:
            return r, "clifford"
    if d_in <= 24:
        r = monomial_equal(U, R, d_in, d_out, phase)
        if r is not None:
            return r, "monomial"
    return None, None
