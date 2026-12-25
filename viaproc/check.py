"""证书独立复查器。

只依赖 ir.py（解析）和 sem.py（一次激活的语义），不依赖 model.py / prove.py。
每条待查的式子先交给 z3，再导出成 SMT-LIB 文本交给 bitwuzla，两个都说 unsat 才算过。

证书内容：
  map  —— 把某些状态叶子写成拼接：常数段 ["c", 位宽, 值] 或
          ["v", 叶子, 高位, 低位, 是否取反]。没列出的叶子就是它自己。记这个映射为 f。
  side —— ["in", 叶子, [值...]]、["ule", 叶子, 上界]，或
          ["ceq", 叶子 g, [值...], 叶子 x, 叶子 y]（g 取这些值之一时 x 等于 y），或
          ["lin", [[系数, 叶子], ...], W, lo, span]：把每个叶子零扩展到 W 位，
          (Σ 系数·叶子 - lo) mod 2^W 按无符号数不超过 span（span = 0 就是线性等式）。
          lin 只出现在格式号 viaproc-cert/2 的证书里。记为 Q。
不变量 Inv(s) 是： f(s) = s 且 Q(s)，s 是两边状态拼在一起。

要查的三条（u 是任意一组叶子取值，状态取 s = f(u)）：
  init  初始状态满足 Inv。
  step  若 Q(f(u))（assume/strict 下再加"这次两边断言都成立"），
        则从 f(u) 走一步得到的状态 n 满足 Inv(n)。
  prop  若 Q(f(u))，则这一步两边观测相等（按 mode 的定义）。
为什么够：任何可达状态 s 满足 Inv(s)，取 u = s 则 f(u) = s，于是 step 给出下一个
状态也满足 Inv，prop 给出这一步观测相等。对步数归纳即得"任意多步都等价"。
另外单独查一条 conflict：同一通道一次激活多次收发这类模型管不了的情况不会发生。

证书里还可以带一串"中间对应点" lemmas: [[A 节点, B 节点], ...]（按 B 的求值顺序）。
意思是：只要 Q(f(u)) 成立，B 的这个内部节点的值就等于 A 的那个节点的值。
复查器求值 B 时走到这样的节点，先生成一条待查式子"Q(f(u)) 且两者不等"（要求 unsat），
然后把 B 这个节点的值换成 A 的式子再往下算。每一条都要单独过两个求解器。
为什么够：按顺序归纳。第 1 条的式子里没有任何替换，查过了它就是真的；第 i 条的式子里只
用到了前 i-1 条的替换，前面都真则替换前后的值在 Q 下相同，所以第 i 条查过了也是真的。
全部查过后，step / prop / conflict 里用的 B 的式子在 Q 下和原样的 B 取值相同，
而这三条本来就带着 Q 这个前提。
节点的名字：proc 顶层节点就是节点名；函数里的节点带调用路径前缀（见 sem.py）。

大数组（元素数 >= ARRAY_MIN_ELEMS 的位向量数组）的处理。证书的写法不变（还是每个元素一条 map），
但如果某个数组 F 的每个元素都恰好写成"等于数组 G 的同下标元素"、G 自己和 F 都没有别的约束，
复查器就不把它们摊成一个个元素，而是把 G 当成求解器里的一个数组变量 U：两边的状态里 F 和 G 都放 U，
走一步以后查"不存在在界内的下标 k 使 F'[k] != G'[k]"。这和逐元素的查法说的是同一件事，只是式子大小
不再跟元素个数成正比。数组项的下标位宽按元素个数向上取到 2 的幂，多出来的下标是"影子格"：
语义里读（越界读最后一个真元素）和写（越界写无效）都碰不到它们，所以它们的内容不影响任何真元素和
任何输出；让 F 和 G 共用一个变量只是顺带假定了两边影子格相同，不影响结论。
自己当基底、没有任何约束的大数组同样用一个数组变量表示。不符合上面两种情况的数组照旧摊开。

证书里两个可选的标志，都只影响复查器怎么写式子：
  canon —— 可对调的运算（加、乘、与、或、异或、相等）把两个操作数排成固定次序。含义不变。
  uf    —— 两个操作数都不是常数的宽乘法、除法、取余写成未解释函数 f(a, b)：只假定"同样的输入给出
           同样的输出"，两边用同一个 f（乘法写成 f(小的, 大的)，所以操作数对调不影响）。
           真正的乘除法是 f 的一种取法，所以这样写的式子若 unsat，
           换回真正的乘除法也 unsat —— 查过的结论照样成立。证书若谎称需要它，后果只会是查不过。
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

import z3

from . import ir
from .sem import (Evaluator, SArr, Z3Backend, array_slots, build_from_leaves, build_with_arrays,
                  index_width, leaves, nonblocking_channels, replace_leaves, type_leaves)

CERT_FORMAT = "viaproc-cert/1"
CERT_FORMAT_LIN = "viaproc-cert/2"     # 和 /1 相同，另外允许 side 里出现 lin 约束
LIN_MAX_WIDTH = 4096
ARRAY_MIN_ELEMS = 64


class CertError(Exception):
    """证书本身格式不对或和 IR 对不上。"""


def _bool(t):
    if z3.is_bv_value(t):
        return z3.BoolVal(t.as_long() == 1)
    return t == z3.BitVecVal(1, 1)


def _eq(a, b):
    return z3.BoolVal(True) if a.eq(b) else a == b


def _and(xs):
    """合取。只有一项时不套 and（有的求解器不接受只有一个参数的 and）。"""
    xs = [x for x in xs if not z3.is_true(x)]
    if not xs:
        return z3.BoolVal(True)
    return xs[0] if len(xs) == 1 else z3.And(xs)


def _or(xs):
    xs = [x for x in xs if not z3.is_false(x)]
    if not xs:
        return z3.BoolVal(False)
    return xs[0] if len(xs) == 1 else z3.Or(xs)


class _Side:
    def __init__(self, tag: str, text: str, be: Z3Backend):
        self.tag = tag
        self.pkg = ir.parse_package(text)
        self.ev = Evaluator(be, self.pkg)
        self.leaf_list: List[Tuple[str, tuple, int]] = []
        for se in self.pkg.proc.state:
            for path, w in type_leaves(se.type):
                self.leaf_list.append((se.name, path, w))

    def state_from(self, terms: List[Any], arrs: Optional[Dict[int, SArr]] = None):
        it = iter(terms)
        if not arrs:
            return {se.name: build_from_leaves(se.type, it) for se in self.pkg.proc.state}
        pos = [0]
        return {se.name: build_with_arrays(se.type, it, pos, arrs) for se in self.pkg.proc.state}

    def leaf_terms(self, state) -> List[Any]:
        out = []
        for se in self.pkg.proc.state:
            out += [b.t for b in leaves(state[se.name])]
        return out

    def big_arrays(self) -> List[Tuple[int, tuple, int]]:
        """状态里够大的位向量数组：[(这一侧第一个叶子的序号, 各维元素个数, 元素位宽)]。"""
        pos, out = [0], []
        for se in self.pkg.proc.state:
            array_slots(se.type, ARRAY_MIN_ELEMS, pos, out)
        return out

    def split(self, state, shapes: Dict[int, tuple]):
        """把状态摊平成叶子项；shapes 指到的数组整个记成数组项（叶子位置放 None）。"""
        terms: List[Any] = []
        arrs: Dict[int, Any] = {}
        pos = [0]
        for se in self.pkg.proc.state:
            self.ev.split_state_value(se.type, state[se.name], pos, shapes, terms, arrs)
        return terms, arrs


def _arr_diff(x, y, dims, tag: str):
    """"两个数组项在某个真元素上不一样"：每一维一个新下标变量，限定在界内。"""
    conds = []
    for d, n in enumerate(dims):
        iw = index_width(n)
        k = z3.BitVec(f"k.{tag}.{d}", iw)
        if n < (1 << iw):
            conds.append(z3.ULT(k, z3.BitVecVal(n, iw)))
        x, y = z3.Select(x, k), z3.Select(y, k)
    return z3.And(conds + [x != y]) if conds else x != y


def _elem(t, dims, e: int):
    """数组项的第 e 个元素（行优先）。"""
    idx = []
    for n in reversed(dims):
        idx.append(e % n)
        e //= n
    for n, k in zip(dims, reversed(idx)):
        t = z3.Select(t, z3.BitVecVal(k, index_width(n)))
    return t


def build_obligations(a_text: str, b_text: str, cert: dict):
    """返回 ({名字: [z3 断言...]}, 说明)。每组断言合起来应当不可满足。"""
    fmt = cert.get("format")
    if fmt not in (CERT_FORMAT, CERT_FORMAT_LIN):
        raise CertError(f"证书格式不认识: {cert.get('format')!r}")
    mode = cert.get("mode")
    if mode not in ("ignore", "assume", "strict"):
        raise CertError(f"mode 不认识: {mode!r}")
    obs_recv = bool(cert.get("obs_recv", True))
    for tag, text in (("a", a_text), ("b", b_text)):
        sha = hashlib.sha256(text.encode()).hexdigest()
        if cert[tag]["sha256"] != sha:
            raise CertError(f"证书里 {tag} 的 sha256 和给的 IR 文件对不上")

    # canon 只影响式子的写法（可对调运算的操作数排成固定次序），不影响含义，所以可以听证书的
    be = Z3Backend(canon=bool(cert.get("canon", False)), uf=bool(cert.get("uf", False)))
    A, B = _Side("A", a_text, be), _Side("B", b_text, be)
    ca, cb = A.pkg.proc.channels, B.pkg.proc.channels
    if set(ca) != set(cb) or any(ca[n].direction != cb[n].direction or ca[n].type != cb[n].type for n in ca):
        raise CertError("两边通道接口不一样")

    # ---- 叶子表和基底变量
    index: Dict[Tuple[str, str, tuple], int] = {}
    widths: List[int] = []
    names: List[str] = []
    for S in (A, B):
        for elem, path, w in S.leaf_list:
            index[(S.tag, elem, tuple(path))] = len(widths)
            widths.append(w)
            names.append(f"u.{S.tag}.{elem}" + "".join(f"[{i}]" for i in path))
    na = len(A.leaf_list)
    u = [z3.BitVec(nm, w) for nm, w in zip(names, widths)]

    def ref(r) -> int:
        try:
            return index[(r[0], r[1], tuple(r[2]))]
        except (KeyError, IndexError, TypeError):
            raise CertError(f"证书引用了不存在的状态叶子: {r!r}")

    # ---- 解析 map
    fmap: Dict[int, List[tuple]] = {}
    for ent in cert.get("map", []):
        li = ref(ent["leaf"])
        if li in fmap:
            raise CertError(f"叶子 {ent['leaf']} 在 map 里出现两次")
        pieces, total = [], 0
        for p in ent["pieces"]:
            if p[0] == "c":
                wd, val = int(p[1]), int(p[2])
                if wd <= 0 or val < 0 or val >> wd:
                    raise CertError(f"常数段不合法: {p!r}")
                pieces.append(("c", wd, val))
            elif p[0] == "v":
                src, hi, lo, inv = ref(p[1]), int(p[2]), int(p[3]), int(p[4])
                if not (0 <= lo <= hi < widths[src]) or inv not in (0, 1):
                    raise CertError(f"位段不合法: {p!r}")
                wd = hi - lo + 1
                pieces.append(("v", src, hi, lo, inv))
            else:
                raise CertError(f"段的种类不认识: {p!r}")
            total += wd
        if total != widths[li]:
            raise CertError(f"叶子 {ent['leaf']} 的各段位宽加起来是 {total}，应为 {widths[li]}")
        fmap[li] = pieces

    def f(li: int, vals: List[Any]):
        pieces = fmap.get(li)
        if pieces is None:
            return vals[li]
        parts = []
        for p in pieces:
            if p[0] == "c":
                parts.append(z3.BitVecVal(p[2], p[1]))
            else:
                _, src, hi, lo, inv = p
                t = vals[src]
                if not (lo == 0 and hi == widths[src] - 1):
                    t = z3.Extract(hi, lo, t)
                parts.append(~t if inv else t)
        return parts[0] if len(parts) == 1 else z3.Concat(*parts)

    # ---- 解析 side
    side: List[tuple] = []
    for q in cert.get("side", []):
        if not isinstance(q, list) or not q:
            raise CertError(f"side 约束写法不对: {q!r}")
        if q[0] == "lin":
            # ["lin", [[系数, 叶子], ...], W, lo, span]
            if fmt != CERT_FORMAT_LIN:
                raise CertError(f"lin 约束只能出现在 {CERT_FORMAT_LIN} 格式的证书里")
            if len(q) != 5 or not isinstance(q[1], list) or not q[1]:
                raise CertError(f"lin 约束写法不对: {q!r}")
            W, lo, span = int(q[2]), int(q[3]), int(q[4])
            if not (1 <= W <= LIN_MAX_WIDTH) or not (0 <= lo < (1 << W)) or not (0 <= span < (1 << W)):
                raise CertError(f"lin 约束不合法: {q!r}")
            terms = []
            for t in q[1]:
                if not isinstance(t, list) or len(t) != 2:
                    raise CertError(f"lin 约束的项写法不对: {q!r}")
                c, x = int(t[0]), ref(t[1])
                if widths[x] > W:
                    raise CertError(f"lin 约束里叶子 {t[1]!r} 比 W 宽: {q!r}")
                terms.append((c % (1 << W), x))
            side.append(("lin", None, (terms, W, lo, span)))
            continue
        li = ref(q[1])
        if q[0] == "in":
            vals = [int(v) for v in q[2]]
            if not vals or any(v < 0 or v >> widths[li] for v in vals):
                raise CertError(f"in 约束不合法: {q!r}")
            side.append(("in", li, vals))
        elif q[0] == "ule":
            bound = int(q[2])
            if bound < 0 or bound >> widths[li]:
                raise CertError(f"ule 约束不合法: {q!r}")
            side.append(("ule", li, bound))
        elif q[0] == "ceq":
            # ["ceq", 叶子 g, [值...], 叶子 x, 叶子 y]：g 取这些值之一时 x == y
            if len(q) != 5:
                raise CertError(f"ceq 约束写法不对: {q!r}")
            vals = [int(v) for v in q[2]]
            x, y = ref(q[3]), ref(q[4])
            if not vals or any(v < 0 or v >> widths[li] for v in vals) or widths[x] != widths[y]:
                raise CertError(f"ceq 约束不合法: {q!r}")
            side.append(("ceq", li, (vals, x, y)))
        else:
            raise CertError(f"side 约束种类不认识: {q!r}")

    def lin_term(arg, vals):
        terms, W, lo, span = arg
        acc = z3.BitVecVal(0, W)
        for c, x in terms:
            t = vals[x]
            if widths[x] < W:
                t = z3.ZeroExt(W - widths[x], t)
            acc = acc + z3.BitVecVal(c, W) * t
        return z3.ULE(acc - z3.BitVecVal(lo, W), z3.BitVecVal(span, W))

    def Q(vals: List[Any]) -> List[Any]:
        out = []
        for kind, li, arg in side:
            if kind == "lin":
                out.append(lin_term(arg, vals))
            elif kind == "in":
                out.append(_or([vals[li] == z3.BitVecVal(v, widths[li]) for v in arg]))
            elif kind == "ceq":
                vs, x, y = arg
                out.append(z3.Implies(_or([vals[li] == z3.BitVecVal(v, widths[li]) for v in vs]),
                                      vals[x] == vals[y]))
            else:
                out.append(z3.ULE(vals[li], z3.BitVecVal(arg, widths[li])))
        return out

    def inv(vals: List[Any]):
        """Inv(vals): f(vals) = vals 且 Q(vals)。"""
        cs = [_eq(f(li, vals), vals[li]) for li in fmap]
        return _and(cs + Q(vals))

    # ---- 大数组：哪些可以整个当数组项（见文件开头的说明）
    fams: List[dict] = []
    for S, base in ((A, 0), (B, na)):
        for start, dims, ew in S.big_arrays():
            cnt = 1
            for d in dims:
                cnt *= d
            fams.append({"S": S, "local": start, "start": base + start, "dims": dims, "ew": ew, "cnt": cnt})
    fam_at = {fm["start"]: fi for fi, fm in enumerate(fams)}
    side_leaves = {q[1] for q in side if q[0] != "lin"}
    for q in side:
        if q[0] == "ceq":
            side_leaves.update(q[2][1:])
        elif q[0] == "lin":
            side_leaves.update(x for _, x in q[2][0])
    kind: Dict[int, Optional[int]] = {}          # 数组序号 -> None（自己当基底）或它等于的那个数组的序号
    for fi, fm in enumerate(fams):
        rng = range(fm["start"], fm["start"] + fm["cnt"])
        if any(li in side_leaves for li in rng):
            continue
        if all(li not in fmap for li in rng):
            kind[fi] = None
            continue
        p0 = fmap.get(fm["start"])
        gi = fam_at.get(p0[0][1]) if p0 and len(p0) == 1 and p0[0][0] == "v" else None
        if gi is None or gi == fi or fams[gi]["dims"] != fm["dims"] or fams[gi]["ew"] != fm["ew"]:
            continue
        off, top = fams[gi]["start"] - fm["start"], fm["ew"] - 1
        if all(fmap.get(li) == [("v", li + off, top, 0, 0)] for li in rng):
            kind[fi] = gi
    whole = {fi: g for fi, g in kind.items() if g is None or kind.get(g, -1) is None}
    whole_leaf: Dict[int, Tuple[int, int]] = {}  # 叶子 -> (数组序号, 第几个元素)
    for fi in whole:
        fm = fams[fi]
        fm["var"] = be.arr_var(f"U.{fm['S'].tag}.{fm['local']}", fm["dims"], fm["ew"])
        for e in range(fm["cnt"]):
            whole_leaf[fm["start"] + e] = (fi, e)
    for fi, g in whole.items():
        if g is None:            # 基底数组的元素就是数组变量的元素（别的叶子的写法里可能引用到）
            fm = fams[fi]
            for e in range(fm["cnt"]):
                u[fm["start"] + e] = _elem(fm["var"], fm["dims"], e)
    use_arr = bool(whole)

    # ---- init（初始状态是常数，逐元素查）
    init_vals = A.leaf_terms(A.ev.init_state()) + B.leaf_terms(B.ev.init_state())
    obligations: Dict[str, List[Any]] = {"init": [z3.Not(inv(init_vals))]}

    # ---- 一步
    if use_arr:
        s = [None if li in whole_leaf else f(li, u) for li in range(len(widths))]
        arrs: Dict[str, Dict[int, SArr]] = {"A": {}, "B": {}}
        shapes: Dict[str, Dict[int, tuple]] = {"A": {}, "B": {}}
        for fi, g in whole.items():
            fm = fams[fi]
            src = fm if g is None else fams[g]
            arrs[fm["S"].tag][fm["local"]] = SArr(fm["dims"], fm["ew"], src["var"])
            shapes[fm["S"].tag][fm["local"]] = (fm["dims"], fm["ew"])
    else:
        s = [f(li, u) for li in range(len(widths))]
    nb = set(nonblocking_channels(A.pkg)) | set(nonblocking_channels(B.pkg))
    inputs = {}
    for c in ca.values():
        if c.direction != "in":
            continue
        terms = [z3.BitVec(f"in.{c.name}#{i}", w) for i, (_, w) in enumerate(type_leaves(c.type))]
        valid = z3.BitVec(f"vld.{c.name}", 1) if c.name in nb else None
        inputs[c.name] = (build_from_leaves(c.type, iter(terms)), valid)
    q_pre = Q(s)

    # ---- 中间对应点
    lemmas = cert.get("lemmas", [])
    by_b: Dict[str, Tuple[int, str]] = {}
    for i, lm in enumerate(lemmas):
        if not (isinstance(lm, (list, tuple)) and len(lm) == 2 and all(isinstance(x, str) for x in lm)):
            raise CertError(f"lemma 写法不对: {lm!r}")
        if lm[1] in by_b:
            raise CertError(f"B 节点 {lm[1]} 在 lemmas 里出现两次")
        by_b[lm[1]] = (i, lm[0])
    need_a = {a for _, a in by_b.values()}
    avals: Dict[str, Any] = {}
    lemma_obs: List[Tuple[int, List[Any]]] = []
    seen_b: set = set()

    def hook_a(key, node, v):
        if key in need_a:
            avals[key] = v
        return v

    def hook_b(key, node, v):
        ent = by_b.get(key)
        if ent is None:
            return v
        i, a_key = ent
        if a_key not in avals:
            raise CertError(f"lemma {i} 引用的 A 节点 {a_key} 不存在")
        if key in seen_b:
            raise CertError(f"lemma {i} 的 B 节点 {key} 被求值了两次")
        la, lb = leaves(avals[a_key]), leaves(v)
        if len(la) != len(lb) or any(x.w != y.w for x, y in zip(la, lb)):
            raise CertError(f"lemma {i} 两边的值形状不一样")
        seen_b.add(key)
        diff = [x.t != y.t for x, y in zip(la, lb) if not x.t.eq(y.t)]
        if diff:
            lemma_obs.append((i, q_pre + [_or(diff)]))
        return replace_leaves(v, iter([x.t for x in la]))

    if use_arr:
        ra = A.ev.step(A.state_from(s[:na], arrs["A"]), inputs, hook_a if lemmas else None)
        rb = B.ev.step(B.state_from(s[na:], arrs["B"]), inputs, hook_b if lemmas else None)
    else:
        ra = A.ev.step(A.state_from(s[:na]), inputs, hook_a if lemmas else None)
        rb = B.ev.step(B.state_from(s[na:]), inputs, hook_b if lemmas else None)
    if len(seen_b) != len(lemmas):
        missing = [lm[1] for lm in lemmas if lm[1] not in seen_b]
        raise CertError(f"lemma 引用的 B 节点不存在: {missing[:5]}")
    for i, asserts in lemma_obs:
        obligations[f"lemma:{i:05d}"] = asserts
    if use_arr:
        ta, aa = A.split(ra.next_state, shapes["A"])
        tb, ab = B.split(rb.next_state, shapes["B"])
        n = ta + tb
        n_arr = {fi: (aa if fams[fi]["S"] is A else ab)[fams[fi]["local"]] for fi in whole}
        for li, pieces in fmap.items():          # 别的叶子的写法里引用了大数组的元素：补上下一个状态里的这个元素
            if li in whole_leaf:
                continue
            for p in pieces:
                if p[0] == "v" and p[1] in whole_leaf and n[p[1]] is None:
                    fi, e = whole_leaf[p[1]]
                    n[p[1]] = _elem(n_arr[fi], fams[fi]["dims"], e)
        # "下一个状态不满足 Inv"：逐条列出可能被违反的地方
        viol = [f(li, n) != n[li] for li in fmap if li not in whole_leaf and not f(li, n).eq(n[li])]
        viol += [z3.Not(q) for q in Q(n)]
        for fi, g in whole.items():
            if g is not None and not n_arr[fi].eq(n_arr[g]):
                viol.append(_arr_diff(n_arr[fi], n_arr[g], fams[fi]["dims"], f"n{fi}"))
        not_inv_next = _or(viol)
    else:
        n = A.leaf_terms(ra.next_state) + B.leaf_terms(rb.next_state)
        not_inv_next = z3.Not(inv(n))

    obs = []
    for c in ca.values():
        if c.direction == "out":
            fa, da = ra.sends[c.name]
            fb, db = rb.sends[c.name]
            obs.append(_eq(fa, fb))
            la, lb = leaves(da), leaves(db)
            if use_arr and [x.w for x in la] != [y.w for y in lb]:   # 一边整数组、一边逐元素：都展开再比
                la, lb = leaves(A.ev.expand_all(da)), leaves(B.ev.expand_all(db))
            if len(la) != len(lb):
                raise CertError("发送数据形状不一样")
            for i, (x, y) in enumerate(zip(la, lb)):
                if isinstance(x, SArr):
                    # 写成"不存在不同的元素"；obs 下面只在被取反的位置用，所以这样写是对的
                    if not x.t.eq(y.t):
                        obs.append(z3.Not(_arr_diff(x.t, y.t, x.dims, f"{c.name}.{i}")))
                else:
                    obs.append(_eq(x.t, y.t))
        elif obs_recv:
            obs.append(_eq(ra.recvs[c.name], rb.recvs[c.name]))
    obs_eq = _and(obs)
    oka, okb = _bool(ra.assert_ok), _bool(rb.assert_ok)
    both = z3.And(oka, okb)
    if mode == "ignore":
        premise, prop = z3.BoolVal(True), obs_eq
    elif mode == "assume":
        premise, prop = both, z3.Implies(both, obs_eq)
    else:
        premise, prop = both, z3.And(oka == okb, z3.Implies(both, obs_eq))

    obligations["step"] = q_pre + [premise, not_inv_next]
    obligations["prop"] = q_pre + [z3.Not(prop)]
    conf = []
    for r in (ra, rb):
        for v in r.conflicts.values():
            if not (z3.is_bv_value(v) and v.as_long() == 0):
                conf.append(_bool(v))
    if conf:
        obligations["conflict"] = q_pre + [premise, _or(conf)]
    info = {"mode": mode, "obs_recv": obs_recv, "leaves": len(widths), "mapped": len(fmap), "side": len(side),
            "lemmas": len(lemmas), "lemma_obligations": len(lemma_obs),
            "asserts_a": ra.n_asserts, "asserts_b": rb.n_asserts}
    if use_arr:
        info["whole_arrays"] = len(whole)
        info["whole_equal"] = sum(1 for g in whole.values() if g is not None)
    return obligations, info


def to_smt2(assertions: List[Any], arrays: bool = False) -> str:
    s = z3.Solver()
    for a in assertions:
        s.add(a)
    return ("(set-logic QF_AUFBV)\n" if arrays else "(set-logic QF_BV)\n") + s.to_smt2()


Z3_RESTARTS = (1 / 16, 1 / 16, 1 / 8, 1 / 4, 1 / 2)   # 每段占总时限的比例，每段换一个随机种子


def run_z3(assertions: List[Any], timeout_s: float, arrays: bool = False) -> Tuple[str, float]:
    """z3 的用时对随机种子非常敏感（实测同一条式子，有的种子 0.1 秒，有的 10 秒还没完），
    所以把时限分成几段，每段换一个种子从头再来。任何一段答出 sat/unsat 就是 z3 的结论；
    全部没答出才算 unknown。总用时不超过 timeout_s。"""
    t0 = time.time()
    for seed, frac in enumerate(Z3_RESTARTS):
        s = z3.SolverFor("QF_AUFBV" if arrays else "QF_BV")
        s.set("timeout", max(1, int(timeout_s * frac * 1000)))
        s.set("random_seed", seed)
        for a in assertions:
            s.add(a)
        r = s.check()
        if r != z3.unknown:
            return str(r), time.time() - t0
    return "unknown", time.time() - t0


def run_bitwuzla(smt2: str, timeout_s: float) -> Tuple[str, float]:
    import bitwuzla
    t0 = time.time()
    tm = bitwuzla.TermManager()
    opts = bitwuzla.Options()
    opts.set(bitwuzla.Option.TIME_LIMIT_PER, max(1, int(timeout_s * 1000)))
    with tempfile.NamedTemporaryFile("w", suffix=".smt2", delete=False) as fh:
        fh.write(smt2)
        path = fh.name
    try:
        parser = bitwuzla.Parser(tm, opts)
        parser.parse(path, True)
        res = parser.bitwuzla().check_sat()
    except bitwuzla.BitwuzlaException as e:
        return f"error: {e}"[:200], time.time() - t0
    finally:
        os.unlink(path)
    name = {bitwuzla.Result.SAT: "sat", bitwuzla.Result.UNSAT: "unsat"}.get(res, "unknown")
    return name, time.time() - t0


def check_certificate(a_text: str, b_text: str, cert: dict, solvers=("z3", "bitwuzla"),
                      timeout_s: float = 300.0, dump_dir: Optional[str] = None,
                      lemma_timeout_s: Optional[float] = None) -> dict:
    """复查证书。返回 {"ok", "ok_any", "level", "conflict_free", "obligations": {...}, "lemmas": {...}, "info": {...}}。

    要过的条目：init、step、prop，加上证书里每一条中间对应点（lemma）。
    ok 为真当且仅当这些条目在所有求解器上都是 unsat。
    ok_any 为真表示每条至少有一个求解器说 unsat、且没有求解器说 sat（另一个求解器超时的情况）。
    lemma 条目很多，结果只给汇总（"lemmas"），没被所有求解器确认的才逐条列出。
    """
    obligations, info = build_obligations(a_text, b_text, cert)
    arrays = bool(info.get("whole_arrays")) or bool(cert.get("uf", False))   # 有数组项或未解释函数就换逻辑
    out: Dict[str, Any] = {"obligations": {}, "info": info}
    if lemma_timeout_s is None:
        lemma_timeout_s = min(timeout_s, 60.0)

    def status_of(rec: Dict[str, Any]) -> str:
        vals = [rec.get(sv) for sv in solvers]
        if any(v == "sat" for v in vals):
            return "sat"
        if all(v == "unsat" for v in vals):
            return "all"
        return "some" if any(v == "unsat" for v in vals) else "none"

    lem = {"count": 0, "all": 0, "some": 0, "none": 0, "sat": 0, "z3_s": 0.0, "bitwuzla_s": 0.0,
           "not_all": {}}
    statuses: Dict[str, str] = {}
    for name, assertions in obligations.items():
        is_lemma = name.startswith("lemma:")
        to = lemma_timeout_s if is_lemma else timeout_s
        rec: Dict[str, Any] = {}
        smt2 = None
        if "bitwuzla" in solvers or dump_dir:
            smt2 = to_smt2(assertions, arrays)
        if dump_dir:
            os.makedirs(dump_dir, exist_ok=True)
            with open(os.path.join(dump_dir, f"{name.replace(':', '_')}.smt2"), "w") as fh:
                fh.write(smt2)
        if "z3" in solvers:
            r, dt = run_z3(assertions, to, arrays)
            rec["z3"], rec["z3_s"] = r, round(dt, 3)
        if "bitwuzla" in solvers:
            r, dt = run_bitwuzla(smt2, to)
            rec["bitwuzla"], rec["bitwuzla_s"] = r, round(dt, 3)
        st = statuses[name] = status_of(rec)
        if is_lemma:
            lem["count"] += 1
            lem[st] += 1
            lem["z3_s"] += rec.get("z3_s", 0.0)
            lem["bitwuzla_s"] += rec.get("bitwuzla_s", 0.0)
            if st != "all" and len(lem["not_all"]) < 50:
                lem["not_all"][name] = rec
        else:
            out["obligations"][name] = rec
    lem["z3_s"], lem["bitwuzla_s"] = round(lem["z3_s"], 3), round(lem["bitwuzla_s"], 3)
    out["lemmas"] = lem

    main = [st for name, st in statuses.items() if name != "conflict"]
    out["ok"] = all(x == "all" for x in main)                 # 每条都被所有求解器确认
    out["ok_any"] = all(x in ("all", "some") for x in main)   # 每条至少被一个求解器确认，且没有求解器说 sat
    out["level"] = "all" if out["ok"] else ("some" if out["ok_any"] else "fail")
    out["refuted"] = any(x == "sat" for x in main)
    out["conflict_free"] = statuses["conflict"] in ("all", "some") if "conflict" in statuses else True
    return out
