"""两个包（优化前 A、优化后 B）的联合符号模型。给证明搜索和找差异用。

注意：证书复查器 check.py 故意不用这个文件，它自己从 ir.py + sem.py 重新搭一遍。

等价的定义（每次激活都比较）：
  - 每个发送通道：两边"发没发"相同；发了的话数据相同。
  - 每个接收通道：两边"这次有没有把数据收走"相同（obs_recv=True 时；官方检查不比这项）。
断言的三种处理方式：
  ignore —— 不管断言（和官方检查一致）。
  assume —— 只在两边断言一直成立的执行上比较。
  strict —— 在此前断言都成立的前提下，两边这次"断言成不成立"也必须相同；都成立时再比输出。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import z3

from . import ir
from .ir import Unsupported
from .sem import (Evaluator, SArr, StepResult, Z3Backend, array_slots, build_from_leaves,
                  build_with_arrays, index_width, leaves, nonblocking_channels, type_leaves)

MODES = ("ignore", "assume", "strict")
ARRAY_MIN_ELEMS = 64     # 状态里元素数不少于这个数的位向量数组，证明时整个当一个数组项，不摊开


def arr_diff(x, y, dims, tag: str):
    """z3 布尔："两个数组项在某个真元素上不一样"。每一维引入一个新下标变量，限定在界内。

    只能用在"要找出不同"的位置（它等价于"存在这样的下标"）；不能取反后当前提用。
    """
    conds = []
    for d, n in enumerate(dims):
        iw = index_width(n)
        k = z3.BitVec(f"k.{tag}.{d}", iw)
        if n < (1 << iw):
            conds.append(z3.ULT(k, z3.BitVecVal(n, iw)))
        x, y = z3.Select(x, k), z3.Select(y, k)
    return z3.And(conds + [x != y]) if conds else x != y



LeafRef = Tuple[str, str, tuple]  # (侧, 状态元素名, 路径)


def state_leaf_list(pkg: ir.Package) -> List[Tuple[str, tuple, int]]:
    """[(状态元素名, 路径, 位宽)]，顺序和 sem.leaves() 摊平状态的顺序一致。"""
    out = []
    for se in pkg.proc.state:
        for path, w in type_leaves(se.type):
            out.append((se.name, path, w))
    return out


def check_interfaces(pa: ir.Package, pb: ir.Package):
    ca, cb = pa.proc.channels, pb.proc.channels
    if set(ca) != set(cb):
        raise Unsupported(f"两边通道名不一样: 只在A {sorted(set(ca) - set(cb))} 只在B {sorted(set(cb) - set(ca))}")
    for name in ca:
        if ca[name].direction != cb[name].direction or ca[name].type != cb[name].type:
            raise Unsupported(f"通道 {name} 两边类型或方向不一样")


def blocking_channels(pkg: ir.Package) -> List[str]:
    out = []
    for n in pkg.proc.nodes.values():
        if n.op == "receive" and n.attrs.get("blocking", "true") != "false":
            if n.attrs["channel"] not in out:
                out.append(n.attrs["channel"])
    return out


def and_(xs):
    """合取。只有一项时不套 and（bitwuzla 不接受只有一个参数的 and）。"""
    xs = [x for x in xs if not z3.is_true(x)]
    if not xs:
        return z3.BoolVal(True)
    return xs[0] if len(xs) == 1 else z3.And(xs)


def or_(xs):
    xs = [x for x in xs if not z3.is_false(x)]
    if not xs:
        return z3.BoolVal(False)
    return xs[0] if len(xs) == 1 else z3.Or(xs)


def b2bool(t):
    """1 位位向量 -> z3 布尔。"""
    if z3.is_bv_value(t):
        return z3.BoolVal(t.as_long() == 1)
    return t == z3.BitVecVal(1, 1)


class Joint:
    def __init__(self, pa: ir.Package, pb: ir.Package, mode: str = "ignore", obs_recv: bool = True,
                 canon: bool = False, uf: bool = False):
        if mode not in MODES:
            raise ValueError(mode)
        check_interfaces(pa, pb)
        self.mode, self.obs_recv = mode, obs_recv
        self.be = Z3Backend(canon, uf)
        self.pkg = {"A": pa, "B": pb}
        self.ev = {"A": Evaluator(self.be, pa), "B": Evaluator(self.be, pb)}
        self.in_ch = [c for c in pa.proc.channels.values() if c.direction == "in"]
        self.out_ch = [c for c in pa.proc.channels.values() if c.direction == "out"]
        self.nb = set(nonblocking_channels(pa)) | set(nonblocking_channels(pb))
        self.blocking = set(blocking_channels(pa)) | set(blocking_channels(pb))
        self.leafs: Dict[str, List[Tuple[str, tuple, int]]] = {
            "A": state_leaf_list(pa), "B": state_leaf_list(pb)}
        self.all_leafs: List[Tuple[str, str, tuple, int]] = (
            [("A",) + x for x in self.leafs["A"]] + [("B",) + x for x in self.leafs["B"]])

    # ---------- 输入
    def fresh_inputs(self, tag: str):
        """每个接收通道一份全新输入。返回 (inputs, 变量清单)。

        变量清单每项: (通道, 'data', 叶子序号, 位宽, z3 变量) 或 (通道, 'valid', 0, 1, z3 变量)。
        """
        inputs, vars_ = {}, []
        for c in self.in_ch:
            terms = []
            for i, (_, w) in enumerate(type_leaves(c.type)):
                v = z3.BitVec(f"in.{c.name}#{i}@{tag}", w)
                terms.append(v)
                vars_.append((c.name, "data", i, w, v))
            data = build_from_leaves(c.type, iter(terms))
            valid = None
            if c.name in self.nb:
                valid = z3.BitVec(f"vld.{c.name}@{tag}", 1)
                vars_.append((c.name, "valid", 0, 1, valid))
            inputs[c.name] = (data, valid)
        return inputs, vars_

    # ---------- 状态
    def state_from_terms(self, side: str, terms: List[Any], arrs: Optional[Dict[int, SArr]] = None) -> Dict[str, Any]:
        """arrs: {这一侧第一个叶子的序号: SArr}，这些位置整个放数组项（terms 里对应的项不用）。"""
        it = iter(terms)
        if not arrs:
            return {se.name: build_from_leaves(se.type, it) for se in self.pkg[side].proc.state}
        pos = [0]
        return {se.name: build_with_arrays(se.type, it, pos, arrs) for se in self.pkg[side].proc.state}

    def leaf_terms(self, side: str, state: Dict[str, Any]) -> List[Any]:
        out = []
        for se in self.pkg[side].proc.state:
            out += [b.t for b in leaves(state[se.name])]
        return out

    def big_arrays(self, side: str, min_elems: int = ARRAY_MIN_ELEMS) -> List[Tuple[int, tuple, int]]:
        """这一侧状态里够大的位向量数组：[(这一侧第一个叶子的序号, 各维元素个数, 元素位宽)]。"""
        pos, out = [0], []
        for se in self.pkg[side].proc.state:
            array_slots(se.type, min_elems, pos, out)
        return out

    def split_terms(self, side: str, state: Dict[str, Any], shapes: Dict[int, tuple]):
        """leaf_terms 的带整数组版本。返回 (叶子项清单, {序号: 数组项})；整数组占的叶子位置是 None。"""
        terms: List[Any] = []
        arrs: Dict[int, Any] = {}
        pos = [0]
        ev = self.ev[side]
        for se in self.pkg[side].proc.state:
            ev.split_state_value(se.type, state[se.name], pos, shapes, terms, arrs)
        return terms, arrs

    def init_leaf_values(self, side: str) -> List[int]:
        ev = self.ev[side]
        return [t.as_long() for t in self.leaf_terms(side, ev.init_state())]

    def step(self, side: str, state: Dict[str, Any], inputs, hook=None) -> StepResult:
        return self.ev[side].step(state, inputs, hook)

    # ---------- 观测
    def obs_parts(self, ra: StepResult, rb: StepResult) -> List[Tuple[str, Any]]:
        """[(标签, 这一项两边相等的 z3 布尔)]。"""
        parts = []
        for c in self.out_ch:
            fa, da = ra.sends[c.name]
            fb, db = rb.sends[c.name]
            parts.append((f"send_fired:{c.name}", fa == fb if not _same(fa, fb) else z3.BoolVal(True)))
            la, lb = leaves(da), leaves(db)
            if [x.w for x in la] != [y.w for y in lb]:     # 一边是整数组、一边是逐元素的：都展开再比
                la, lb = leaves(self.ev["A"].expand_all(da)), leaves(self.ev["B"].expand_all(db))
            # 整数组的"相等"写成"不存在不同的元素"，所以这一项只能用在被取反的位置（查性质时就是这样用的）。
            eqs = []
            for i, (x, y) in enumerate(zip(la, lb)):
                if _same(x.t, y.t):
                    continue
                if isinstance(x, SArr):
                    eqs.append(z3.Not(arr_diff(x.t, y.t, x.dims, f"{c.name}.{i}")))
                else:
                    eqs.append(x.t == y.t)
            parts.append((f"send_data:{c.name}", and_(eqs)))
        if self.obs_recv:
            for c in self.in_ch:
                xa, xb = ra.recvs[c.name], rb.recvs[c.name]
                parts.append((f"recv:{c.name}", xa == xb if not _same(xa, xb) else z3.BoolVal(True)))
        return parts

    def formulas(self, ra: StepResult, rb: StepResult):
        """返回 (step_premise, prop, parts)。

        step_premise: 这次激活"算数"的前提（assume/strict 下是两边断言都成立）。
        prop: 这次激活必须满足的性质。
        """
        parts = self.obs_parts(ra, rb)
        obs_eq = and_([p for _, p in parts])
        oka, okb = b2bool(ra.assert_ok), b2bool(rb.assert_ok)
        both = z3.And(oka, okb)
        if self.mode == "ignore":
            return z3.BoolVal(True), obs_eq, parts
        if self.mode == "assume":
            return both, z3.Implies(both, obs_eq), parts
        return both, z3.And(oka == okb, z3.Implies(both, obs_eq)), parts + [("assert_ok", oka == okb)]

    def conflict_any(self, ra: StepResult, rb: StepResult):
        """[(标签, z3 布尔: 这项冲突发生)]。"""
        out = []
        for side, r in (("A", ra), ("B", rb)):
            for k, v in r.conflicts.items():
                if z3.is_bv_value(v) and v.as_long() == 0:
                    continue
                out.append((f"{side}.{k}", b2bool(v)))
        return out


def _same(a, b) -> bool:
    return a.eq(b)


def inputs_from_model(joint: "Joint", vars_, get) -> Dict[str, Tuple[Any, int]]:
    """把求解器模型里的输入变量取值还原成 {通道: (Python 数据, valid)}。"""
    per: Dict[str, Dict[int, int]] = {}
    valid: Dict[str, int] = {}
    for ch, kind, i, _w, var in vars_:
        if kind == "data":
            per.setdefault(ch, {})[i] = get(var)
        else:
            valid[ch] = get(var)
    out = {}
    for c in joint.in_ch:
        vals = per.get(c.name, {})
        it = iter([vals[i] for i in sorted(vals)])
        out[c.name] = (py_from_leaves(c.type, it), valid.get(c.name, 1))
    return out


def py_from_leaves(t: ir.Type, it):
    k = t[0]
    if k == "bits":
        return next(it) if t[1] else 0
    if k == "token":
        return None
    if k == "tuple":
        return [py_from_leaves(x, it) for x in t[1]]
    return [py_from_leaves(t[1], it) for _ in range(t[2])]


# ================================================================ 求解
Z3_FIRST_SLICE = 6.0     # 先让 z3 试这么多秒，不行再换 bitwuzla
SOLVE_STATS = {"z3": 0, "bitwuzla": 0, "z3_s": 0.0, "bitwuzla_s": 0.0}


Z3_RESTARTS = (0.25, 0.25, 0.5)   # z3 用时对随机种子很敏感：时限分三段，每段换一个种子重来


class _Z3Model:
    """求解器模型的取值函数：m(位向量变量) -> 整数；m.array(数组变量, 各维元素个数) -> 全部元素（行优先）。"""

    def __init__(self, m):
        self.m = m

    def __call__(self, v):
        return self.m.eval(v, model_completion=True).as_long()

    def array(self, var, dims) -> List[int]:
        out: List[int] = []

        def rec(t, ds):
            iw = index_width(ds[0])
            for k in range(ds[0]):
                s = z3.Select(t, z3.BitVecVal(k, iw))
                if len(ds) == 1:
                    out.append(self.m.eval(s, model_completion=True).as_long())
                else:
                    rec(s, ds[1:])
        rec(var, list(dims))
        return out


class _BzModel:
    def __init__(self, bz, tm, parser):
        import bitwuzla
        self._kind = bitwuzla.Kind.ARRAY_SELECT
        self.bz, self.tm, self.parser = bz, tm, parser     # parser 要留着，不然项会被回收
        self.vals: Dict[str, int] = {}
        self.arrs: Dict[str, Any] = {}
        for t in parser.get_declared_funs():
            name = t.symbol()
            if name.startswith("|") and name.endswith("|"):
                name = name[1:-1]
            if t.sort().is_array():
                self.arrs[name] = t
            elif t.sort().is_bv():      # 未解释函数的符号不取值
                self.vals[name] = int(bz.get_value(t).value(10))

    def __call__(self, v):
        return self.vals.get(v.decl().name(), 0)

    def array(self, var, dims) -> List[int]:
        t0 = self.arrs.get(var.decl().name())
        out: List[int] = []
        if t0 is None:           # 这个数组没出现在式子里，取什么都行
            n = 1
            for d in dims:
                n *= d
            return [0] * n

        def rec(t, ds):
            isort = t.sort().array_index()
            for k in range(ds[0]):
                s = self.tm.mk_term(self._kind, [t, self.tm.mk_bv_value(isort, k)])
                if len(ds) == 1:
                    out.append(int(self.bz.get_value(s).value(10)))
                else:
                    rec(s, ds[1:])
        rec(t0, list(dims))
        return out


def _z3_solve(assertions, timeout_s: float, arrays: bool = False):
    for seed, frac in enumerate(Z3_RESTARTS):
        s = z3.SolverFor("QF_AUFBV" if arrays else "QF_BV")
        s.set("timeout", max(1, int(timeout_s * frac * 1000)))
        s.set("random_seed", seed)
        for a in assertions:
            s.add(a)
        r = s.check()
        if r == z3.sat:
            m = s.model()
            if arrays:
                return "sat", _Z3Model(m)
            return "sat", lambda v, m=m: m.eval(v, model_completion=True).as_long()
        if r == z3.unsat:
            return "unsat", None
    return "unknown", None


def _bitwuzla_solve(assertions, timeout_s: float, arrays: bool = False):
    import os
    import tempfile

    import bitwuzla
    s = z3.Solver()
    for a in assertions:
        s.add(a)
    smt2 = ("(set-logic QF_AUFBV)\n" if arrays else "(set-logic QF_BV)\n") + s.to_smt2()
    tm = bitwuzla.TermManager()
    opts = bitwuzla.Options()
    opts.set(bitwuzla.Option.PRODUCE_MODELS, True)
    opts.set(bitwuzla.Option.TIME_LIMIT_PER, max(1, int(timeout_s * 1000)))
    with tempfile.NamedTemporaryFile("w", suffix=".smt2", delete=False) as fh:
        fh.write(smt2)
        path = fh.name
    try:
        parser = bitwuzla.Parser(tm, opts)
        parser.parse(path, True)
        bz = parser.bitwuzla()
        res = bz.check_sat()
        if res == bitwuzla.Result.SAT and arrays:
            return "sat", _BzModel(bz, tm, parser)
        if res == bitwuzla.Result.SAT:
            vals = {}
            for t in parser.get_declared_funs():
                name = t.symbol()
                if name.startswith("|") and name.endswith("|"):
                    name = name[1:-1]
                vals[name] = int(bz.get_value(t).value(10))
            return "sat", lambda v: vals.get(v.decl().name(), 0)
        return ("unsat" if res == bitwuzla.Result.UNSAT else "unknown"), None
    except bitwuzla.BitwuzlaException:
        return "unknown", None
    finally:
        os.unlink(path)


def solve(assertions, timeout_s: float, z3_slice: Optional[float] = None, arrays: bool = False):
    """求解一组断言。返回 ('sat'|'unsat'|'unknown', 取值函数)。

    取值函数接受一个 z3 变量，返回它在模型里的整数值。
    先让 z3 试一小段时间（小题它最快），不行再把同一题导出给 bitwuzla。
    这里的结果只用来"找"证书和反例，不需要被信任。
    arrays: 式子里有整数组项时要说明（换成带数组的逻辑；取值函数多一个 .array()）。
    """
    import time as _t
    t0 = _t.time()
    first = min(Z3_FIRST_SLICE if z3_slice is None else z3_slice, timeout_s)
    res, get = _z3_solve(assertions, first, arrays)
    SOLVE_STATS["z3"] += 1
    SOLVE_STATS["z3_s"] += _t.time() - t0
    if res != "unknown":
        return res, get
    left = timeout_s - (_t.time() - t0)
    if left <= 0.5:
        return "unknown", None
    t1 = _t.time()
    res, get = _bitwuzla_solve(assertions, left, arrays)
    SOLVE_STATS["bitwuzla"] += 1
    SOLVE_STATS["bitwuzla_s"] += _t.time() - t1
    return res, get


def solve_both(assertions, z3_timeout: float, bz_timeout: float, arrays: bool = False) -> str:
    """两个求解器都问一遍。都说 unsat 返回 "unsat"；有一个说 sat 返回 "sat"；
    只有一个说 unsat（另一个没算完）返回 "unsat1"；都没算完返回 "unknown"。"""
    return solve_both_model(assertions, z3_timeout, bz_timeout, arrays)[0]


def solve_both_model(assertions, z3_timeout: float, bz_timeout: float, arrays: bool = False):
    """同 solve_both，多返回一样东西：结果是 "sat" 时的取值函数（别的结果是 None）。"""
    import time as _t
    t0 = _t.time()
    r1, get = _z3_solve(assertions, z3_timeout, arrays)
    SOLVE_STATS["z3"] += 1
    SOLVE_STATS["z3_s"] += _t.time() - t0
    if r1 == "sat":
        return "sat", get
    t1 = _t.time()
    r2, get = _bitwuzla_solve(assertions, bz_timeout, arrays)
    SOLVE_STATS["bitwuzla"] += 1
    SOLVE_STATS["bitwuzla_s"] += _t.time() - t1
    if r2 == "sat":
        return "sat", get
    n = (r1 == "unsat") + (r2 == "unsat")
    return ("unsat" if n == 2 else ("unsat1" if n == 1 else "unknown")), None
