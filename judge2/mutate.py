"""Перенесено из ветки judge-v2 (judge/qjudge/mutate.py) без изменений логики.

Мутанты эталонных решений: датасет «почти верных» решений для измерения качества тестов.

Мутация делается в исходном коде `reference.py` (AST), а не в готовой схеме. Так получаются ошибки,
которые проявляются только при некоторых значениях параметров: сдвиг границы цикла, `n // 2` вместо
`(n + 1) // 2`, перепутанные управляющий и целевой кубиты внутри ветки `if`. Именно такие ошибки делают
участники, и именно их пропускает проверка на нескольких «удобных» n.

Операторы мутаций:
    const      целое c → c+1, c−1
    arith      + ↔ −,  // → / (и наоборот невозможен),  * → +
    compare    < ↔ <=, > ↔ >=, == ↔ !=
    gate       h↔x, x↔y, z↔s, s↔sdg, t↔tdg, cx↔cz, cz↔cx, ccx↔ccz, rx↔ry, ry↔rz, swap→cx, cp→crz
    swapargs   qc.cx(a, b) → qc.cx(b, a)
    negate     угол θ → −θ у rx/ry/rz/p/cp/crz/cry/crx
    delete     удалить вызов qc.<гейт>(...)
"""
from __future__ import annotations

import ast
import copy
import types
from dataclasses import dataclass

GATE_SWAP = {"h": "x", "x": "y", "y": "x", "z": "s", "s": "sdg", "sdg": "s", "t": "tdg", "tdg": "t",
             "cx": "cz", "cz": "cx", "ccx": "ccz", "ccz": "ccx", "rx": "ry", "ry": "rz", "rz": "rx",
             "swap": "cx", "cp": "crz", "cy": "cx", "ch": "cx", "sx": "h", "mcx": "mcp_z", "p": "rz",
             "cry": "crx", "crx": "cry", "crz": "cp"}
ANGLE_GATES = {"rx", "ry", "rz", "p", "cp", "crz", "cry", "crx", "u", "mcp", "rzz", "ryy", "rxx"}
QUBIT_GATES = set(GATE_SWAP) | {"mcx", "mcp", "cswap", "iswap"}


@dataclass
class Mutant:
    task: str
    kind: str
    line: int
    desc: str
    source: str
    solve: object = None


class _Sites(ast.NodeVisitor):
    def __init__(self):
        self.sites = []

    def visit_Constant(self, node):
        if isinstance(node.value, int) and not isinstance(node.value, bool) and abs(node.value) < 1000:
            self.sites.append(("const", node))

    def visit_BinOp(self, node):
        if isinstance(node.op, (ast.Add, ast.Sub, ast.FloorDiv, ast.Mult)):
            self.sites.append(("arith", node))
        self.generic_visit(node)

    def visit_Compare(self, node):
        if len(node.ops) == 1 and isinstance(node.ops[0], (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)):
            self.sites.append(("compare", node))
        self.generic_visit(node)

    def visit_Call(self, node):
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr in QUBIT_GATES | ANGLE_GATES:
            if f.attr in GATE_SWAP:
                self.sites.append(("gate", node))
            if f.attr in ANGLE_GATES and node.args:
                self.sites.append(("negate", node))
            nq = len(node.args) - (1 if f.attr in ANGLE_GATES else 0)
            if nq >= 2 and f.attr not in ("mcx", "mcp"):
                self.sites.append(("swapargs", node))
        self.generic_visit(node)

    def visit_Expr(self, node):
        c = node.value
        if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr in QUBIT_GATES | ANGLE_GATES:
            self.sites.append(("delete", node))
        self.generic_visit(node)


_FLIP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}


def _variants(kind, node):
    """Изменения узла на месте: список (описание, функция-применитель)."""
    out = []
    if kind == "const":
        v = node.value
        for d in (1, -1):
            if v + d >= 0:
                out.append((f"{v}→{v + d}", lambda n, d=d: setattr(n, "value", n.value + d)))
    elif kind == "arith":
        op = type(node.op)
        alt = {ast.Add: [ast.Sub], ast.Sub: [ast.Add], ast.FloorDiv: [ast.Mult], ast.Mult: [ast.Add]}[op]
        for a in alt:
            out.append((f"{op.__name__}→{a.__name__}", lambda n, a=a: setattr(n, "op", a())))
    elif kind == "compare":
        op = type(node.ops[0])
        out.append((f"{op.__name__}→{_FLIP[op].__name__}", lambda n: setattr(n, "ops", [_FLIP[type(n.ops[0])]()])))
    elif kind == "gate":
        g = node.func.attr
        new = GATE_SWAP[g]
        if new == "mcp_z":
            return out
        out.append((f"{g}→{new}", lambda n, new=new: setattr(n.func, "attr", new)))
    elif kind == "negate":
        out.append(("θ→−θ", lambda n: n.args.__setitem__(0, ast.UnaryOp(op=ast.USub(), operand=n.args[0]))))
    elif kind == "swapargs":
        off = 1 if node.func.attr in ANGLE_GATES else 0
        out.append(("аргументы местами",
                    lambda n, off=off: n.args.__setitem__(slice(off, off + 2), [n.args[off + 1], n.args[off]])))
    elif kind == "delete":
        out.append(("удалён гейт", lambda n: setattr(n, "value", ast.Constant(value=None))))
    return out


def mutants(task_id: str, source: str, limit: int | None = None) -> list[Mutant]:
    tree = ast.parse(source)
    v = _Sites()
    v.visit(tree)
    out = []
    for i, (kind, node) in enumerate(v.sites):
        for desc, apply in _variants(kind, node):
            t2 = copy.deepcopy(tree)
            target = _Sites()
            target.visit(t2)
            k2, n2 = target.sites[i]
            assert k2 == kind
            apply(n2)
            ast.fix_missing_locations(t2)
            try:
                src = ast.unparse(t2)
            except Exception:  # noqa: BLE001
                continue
            out.append(Mutant(task_id, kind, getattr(node, "lineno", 0), desc, src))
    seen, uniq = set(), []
    for m in out:
        if m.source not in seen and m.source != ast.unparse(tree):
            seen.add(m.source)
            uniq.append(m)
    return uniq[:limit] if limit else uniq


class Timeout(Exception):
    pass


def _alarm(signum, frame):  # noqa: ARG001
    raise Timeout("превышено время построения схемы")


def load_solve(src: str, name="solve", seconds=0.5):
    """Мутант как функция; бесконечный цикл после мутации прерывается через `seconds` (как TL в судье)."""
    import signal
    mod = types.ModuleType("mutant")
    exec(compile(src, "<mutant>", "exec"), mod.__dict__)  # noqa: S102 — код из банка задач
    fn = getattr(mod, name)

    def guarded(*a, **kw):
        old = signal.signal(signal.SIGALRM, _alarm)
        signal.setitimer(signal.ITIMER_REAL, seconds)
        try:
            return fn(*a, **kw)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)
    return guarded
