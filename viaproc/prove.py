"""无界等价证明：模拟猜关系 → 反复剔除站不住的 → 查性质 → 出证书。

这里的代码不需要被信任：它只负责"找"证书，证书对不对由 check.py 独立复查。
出错的后果只会是证不出来（UNKNOWN），不会是错证。

证书的样子（见 docs/证书格式.md）：
  map  —— 把两边每个状态叶子写成"基底叶子"的拼接：常数段、某个叶子的一段位、或其取反。
          没列出的叶子就是它自己。记这个映射为 f。
  side —— 额外的约束：取值集合 in、无符号上界 ule、按阶段相等 ceq，
          以及（第三轮才用）状态之间的算术关系 lin：Σ 系数·叶子 落在一个模 2^W 的区间里。记为 Q。
  不变量是：  联合状态 s 满足  f(s) = s  且  Q(s)。

关系是这样猜的：随机模拟两边，按位记录每个状态位在所有样本里的取值序列；
序列相同（或恰好相反）的位归为一类，全 0 / 全 1 的归为常数。
然后问求解器"从满足当前关系的状态走一步，关系还成立吗"；不成立就把反例的
后继状态当作新样本加进去重新分类，直到稳定。
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import z3

from . import ir
from .lemma import LemmaEngine
from .model import ARRAY_MIN_ELEMS, SOLVE_STATS, Joint, arr_diff, inputs_from_model, or_, solve
from .sem import SArr, index_width
from .sim import JointSim, compare_activation

CERT_FORMAT = "viaproc-cert/1"
CERT_FORMAT_LIN = "viaproc-cert/2"    # 证书里用到 lin 约束时用这个格式号（老的复查器会拒绝，不会误收）


@dataclass
class ProveOptions:
    mode: str = "ignore"
    obs_recv: bool = True
    runs: int = 48
    steps: int = 48
    seed: int = 20261213
    query_timeout: float = 30.0
    budget: float = 300.0
    max_rounds: int = 600
    cti_per_round: int = 8        # 每轮最多取几个反例；一轮取满就翻倍
    cti_max: int = 256
    sim_max_runs: int = 4096      # 初始模拟最多跑几组（看起来还在变就接着跑）
    array_generalize: bool = True  # 数组按整体归纳（见 Samples._generalize_arrays）
    arrays: bool = True            # 大数组整个当一个数组项交给求解器（见 Samples.whole_partners）
    array_min: int = ARRAY_MIN_ELEMS
    second_round: bool = True      # 第一轮没证出来时，换"第二轮"的设置再证一次（见 prove()）
    second_budget: Optional[float] = None   # 第二轮的时间上限；不给就和 budget 一样
    canon: bool = False            # 第二轮用：可对调的运算把操作数排成固定次序（见 sem.Z3Backend）
    extended: bool = False         # 第二轮用：多猜一种关系——"某个阶段变量取这些值时，两边这个量相等"
    uf: bool = False               # 第二轮用：宽乘除法先写成未解释函数来证（见 sem.Z3Backend、prove_second）
    lemma_refine: bool = False     # 第二轮用：对应点候选被举出反例时，把反例加进样本刷新候选（见 lemma.LemmaEngine.on_sat）
    lemmas: str = "on"          # on: 一开始就用中间对应点；auto: 求解器超时才启用；off: 不用
    lemma_samples: int = 48
    lemma_timeout: float = 4.0    # 每条对应点给 bitwuzla 的时间
    lemma_z3_slice: float = 1.5   # 每条对应点给 z3 的时间
    burst: int = 24
    side_candidates: bool = True
    max_strikes: int = 3
    in_set_max: int = 8
    arith: bool = False            # 第三轮用：多猜状态之间的算术关系（线性等式、差的区间、大小顺序，见 derive_lin）
    arith_rows: int = 2048         # 为猜算术关系留多少个样本状态（反例的后继状态另外全留）
    arith_pool: int = 64           # 参与两两配对的叶子最多几个
    arith_triple_pool: int = 40    # 参与三个一组配对的叶子最多几个
    arith_max_width: int = 64      # 位宽超过这个的叶子不参与
    arith_max: int = 600           # 一轮最多出几条算术关系候选


@dataclass
class ProveResult:
    verdict: str                     # EQUIVALENT | UNKNOWN | SIM_DIFF
    reason: str = ""
    cert: Optional[dict] = None
    sim_diff: Optional[dict] = None
    stats: Dict[str, Any] = field(default_factory=dict)


# ================================================================ 样本和按位分类
class Samples:
    def __init__(self, widths: List[int], in_set_max: int):
        self.widths = widths
        self.n = 0
        self.sig: List[List[int]] = [[0] * w for w in widths]   # sig[叶子][位] = 取值序列（最早的样本在最高位）
        self.vals: List[Optional[set]] = [set() for _ in widths]
        self.maxv = [0] * len(widths)
        self.in_set_max = in_set_max
        self.rows: Optional[List[List[int]]] = None   # 第三轮才留：样本状态本身（见 enable_rows）
        self.pinned: List[List[int]] = []

    def enable_rows(self, cap: int, seed: int):
        """开始保留样本状态本身（猜算术关系要看具体取值，按位的序列不够）。
        普通样本最多留 cap 个（蓄水池抽样），钉住的样本（初始状态、反例的后继状态）全留。"""
        self.rows = []
        self.row_cap = cap
        self.row_seen = 0
        self.row_rng = random.Random(seed ^ 0x5A17)

    def row_list(self) -> List[List[int]]:
        return self.pinned + (self.rows or [])

    def add(self, batch: List[List[int]], pin: int = 0):
        """pin: batch 的前 pin 个是要钉住的样本（只在保留样本状态时有意义）。"""
        k = len(batch)
        if not k:
            return
        if self.rows is not None:
            self.pinned.extend(batch[:pin])
            for r in batch[pin:]:
                self.row_seen += 1
                if len(self.rows) < self.row_cap:
                    self.rows.append(r)
                else:
                    j = self.row_rng.randrange(self.row_seen)
                    if j < self.row_cap:
                        self.rows[j] = r
        for li, w in enumerate(self.widths):
            col = [s[li] for s in batch]
            m = max(col)
            if m > self.maxv[li]:
                self.maxv[li] = m
            vs = self.vals[li]
            if vs is not None:
                vs.update(col)
                if len(vs) > self.in_set_max:
                    self.vals[li] = None
            fmt = f"0{w}b"
            strs = [format(v, fmt) for v in col]
            row = self.sig[li]
            for pos, chars in enumerate(zip(*strs)):
                bit = w - 1 - pos
                row[bit] = (row[bit] << k) | int("".join(chars), 2)
        self.n += k

    def whole_partners(self, whole) -> List[Optional[int]]:
        """给每个"整个当数组项"的大数组找对方：B 侧的数组如果在所有样本里和 A 侧某个同形状数组
        逐元素处处相等，就记成"等于它"。返回 [对方在 whole 里的序号，或 None（自己当基底）]。"""
        out: List[Optional[int]] = [None] * len(whole)
        taken = set()
        sig = self.sig
        for fi, f in enumerate(whole):
            if f["side"] != "B":
                continue
            mine = sig[f["start"]:f["start"] + f["cnt"]]
            for gi, g in enumerate(whole):
                if g["side"] != "A" or gi in taken or g["dims"] != f["dims"] or g["ew"] != f["ew"]:
                    continue
                if mine == sig[g["start"]:g["start"] + g["cnt"]]:
                    out[fi] = gi
                    taken.add(gi)
                    break
        return out

    def derive_map(self, families=None, whole=None):
        """按位分类，返回 (每个叶子的拼接段清单, 统计, 大数组的对方清单)。

        段：('c', 位宽, 值) 或 ('v', 叶子序号, 高位, 低位, 是否取反)，高位在前。
        families: 见 leaf_families()；给了就对数组做"按整体归纳"。
        whole: 整个当数组项的大数组清单（见 _prove_once）。它们的关系只有两种：整个等于对方数组，
               或者自己当基底；元素一级的细关系（某几位恒为 0 之类）不记。
        """
        n = self.n
        mask = (1 << n) - 1
        top = n - 1
        rep: Dict[int, Tuple[int, int, int]] = {}
        rows: List[List[tuple]] = []
        fam_of = families[0] if families else {}
        by_leaf: Dict[Tuple[int, int], List[int]] = {}   # (归一化序列, 叶子) -> 有这个序列的位；只给数组元素建
        for li, w in enumerate(self.widths):
            row: List[tuple] = [()] * w
            sigs = self.sig[li]
            infam = li in fam_of
            for bit in range(w):
                s = sigs[bit]
                inv = (s >> top) & 1
                canon = s ^ mask if inv else s
                if canon == 0:
                    row[bit] = ("c", inv)
                else:
                    if infam:
                        by_leaf.setdefault((canon, li), []).append(bit)
                    r = rep.get(canon)
                    if r is None:
                        rep[canon] = (li, bit, inv)
                        row[bit] = ("v", li, bit, 0)
                    else:
                        row[bit] = ("v", r[0], r[1], inv ^ r[2])
            rows.append(row)
        if families:
            self._generalize_arrays(rows, families, mask, by_leaf)
        partners: List[Optional[int]] = []
        if whole:
            partners = self.whole_partners(whole)
            for fi, f in enumerate(whole):
                gi = partners[fi]
                off = 0 if gi is None else whole[gi]["start"] - f["start"]
                ew = f["ew"]
                for li in range(f["start"], f["start"] + f["cnt"]):
                    tgt = li + off
                    rows[li] = [("v", tgt, j, 0) for j in range(ew)]
        n_const = sum(1 for row in rows for e in row if e[0] == "c")
        n_rep = sum(1 for li, row in enumerate(rows) for b, e in enumerate(row) if e == ("v", li, b, 0))
        maps = [_pieces(row, w) for row, w in zip(rows, self.widths)]
        return maps, {"bits": sum(self.widths), "const_bits": n_const, "base_bits": n_rep}, partners

    def _generalize_arrays(self, rows, families, mask, by_leaf):
        """数组按整体归纳：同一个数组的各个元素，同一位上取"全体通用"的同一种关系。

        随机模拟很难把大数组的每个元素每一位都跑到；没跑到的元素看起来像常数，
        只能靠求解器一个个纠正。这里对每个数组的每一位，在"变过的元素"身上找一种
        所有元素（包括没变过的）在已有样本上都不矛盾的写法，按优先级：
          1. 等于另一个数组同下标元素的同一位；2. 等于另一个数组同下标元素的别的位（可取反）；
          3. 等于本元素更低的某一位（可取反）。
        找不到通用写法、但有元素的这一位谁也不等于（它自己就是基底）时，全体都当基底。
        两样都不是就保持原样。
        这只是换一种猜法，猜得对不对照样由后面的求解器查，不影响结论的可靠性。

        注意次序：目标一定排在前面（叶子序号更小，或同叶子位更低），
        所以最后按次序扫一遍就能把所有指向解析到真正的基底位上。
        如果只改数组自己、不重新解析别人对它的指向，会出现"A 的某位放开了，
        B 的对应位却还指着 A 的旧代表位"，求解器给的反例就会把 A、B 本来相等的关系打掉。
        """
        fam_of, members, member_at = families
        sig = self.sig
        top = self.n - 1
        nfam = len(members)
        for fid, mem in enumerate(members):
            w = self.widths[mem[0][0]]
            for j in range(w):
                first, has_rep = None, False
                for li, idx in mem:
                    e = rows[li][j]
                    if e[0] == "c":
                        continue
                    if first is None:
                        first = (li, idx)
                    if e[1] == li and e[2] == j:
                        has_rep = True
                if first is None:
                    continue                      # 这一位所有元素都没变过，保持常数
                li0, idx0 = first
                s0 = sig[li0][j]
                i0 = (s0 >> top) & 1
                c0 = s0 ^ mask if i0 else s0
                cands = []
                for f2 in range(nfam):
                    if f2 == fid:
                        continue
                    l2 = member_at.get((f2, idx0))
                    if l2 is None or l2 >= li0:
                        continue
                    for b2 in by_leaf.get((c0, l2), ()):
                        inv = i0 ^ ((sig[l2][b2] >> top) & 1)
                        cands.append((0 if (b2 == j and not inv) else 1, f2, b2, inv))
                for b2 in by_leaf.get((c0, li0), ()):
                    if b2 < j:
                        inv = i0 ^ ((sig[li0][b2] >> top) & 1)
                        cands.append((2, -1, b2, inv))
                cands.sort()
                chosen = None
                for _prio, f2, b2, inv in cands:
                    tgt = []
                    for li, idx in mem:
                        l2 = li if f2 < 0 else member_at.get((f2, idx))
                        if l2 is None or (f2 >= 0 and l2 >= li):
                            tgt = None
                            break
                        want = sig[l2][b2] ^ mask if inv else sig[l2][b2]
                        if sig[li][j] != want:
                            tgt = None
                            break
                        tgt.append(l2)
                    if tgt is not None:
                        chosen = (tgt, b2, inv)
                        break
                if chosen is not None:
                    tgt, b2, inv = chosen
                    for (li, _), l2 in zip(mem, tgt):
                        rows[li][j] = ("v", l2, b2, inv)
                elif has_rep:
                    for li, _ in mem:
                        rows[li][j] = ("v", li, j, 0)
        # 按次序把所有指向解析到基底位（目标都排在前面，已经解析好了）
        for li, row in enumerate(rows):
            for j, e in enumerate(row):
                if e[0] != "v" or (e[1] == li and e[2] == j):
                    continue
                t = rows[e[1]][e[2]]
                if t[0] == "c":
                    row[j] = ("c", t[1] ^ e[3])
                else:
                    row[j] = ("v", t[1], t[2], t[3] ^ e[3])


def _pieces(row: List[tuple], w: int) -> List[tuple]:
    out = []
    i = w - 1
    while i >= 0:
        e = row[i]
        if e[0] == "c":
            j, val = i, 0
            while j >= 0 and row[j][0] == "c":
                val = (val << 1) | row[j][1]
                j -= 1
            out.append(("c", i - j, val))
            i = j
        else:
            _, leaf, b, inv = e
            j, bb = i - 1, b - 1
            while j >= 0 and row[j][0] == "v" and row[j][1] == leaf and row[j][2] == bb and row[j][3] == inv:
                j -= 1
                bb -= 1
            out.append(("v", leaf, b, bb + 1, inv))
            i = j
    return out


def is_identity(pieces: List[tuple], li: int, w: int) -> bool:
    return len(pieces) == 1 and pieces[0] == ("v", li, w - 1, 0, 0)


def apply_sym(pieces: List[tuple], vals: List[Any], widths: List[int]):
    parts = []
    for p in pieces:
        if p[0] == "c":
            parts.append(z3.BitVecVal(p[2], p[1]))
        else:
            _, leaf, hi, lo, inv = p
            t = vals[leaf]
            if not (lo == 0 and hi == widths[leaf] - 1):
                t = z3.Extract(hi, lo, t)
            parts.append(~t if inv else t)
    return parts[0] if len(parts) == 1 else z3.Concat(*parts)


def apply_conc(pieces: List[tuple], vals: List[int]) -> int:
    r = 0
    for p in pieces:
        if p[0] == "c":
            r = (r << p[1]) | p[2]
        else:
            _, leaf, hi, lo, inv = p
            wd = hi - lo + 1
            x = (vals[leaf] >> lo) & ((1 << wd) - 1)
            if inv:
                x ^= (1 << wd) - 1
            r = (r << wd) | x
    return r


def lin_sym(arg: tuple, vals: List[Any], widths: List[int]):
    """lin 约束 ((系数, 叶子)...), W, lo, span 的式子：(Σ 系数·zext_W(叶子) - lo) mod 2^W ≤ span（无符号）。"""
    terms, W, lo, span = arg
    M = (1 << W) - 1
    acc = None
    for c, li in terms:
        t = vals[li]
        if widths[li] < W:
            t = z3.ZeroExt(W - widths[li], t)
        c &= M
        if c == M:
            t = -t
        elif c != 1:
            t = z3.BitVecVal(c, W) * t
        acc = t if acc is None else acc + t
    if span == 0:
        return acc == z3.BitVecVal(lo, W)
    if lo:
        acc = acc - z3.BitVecVal(lo, W)
    return z3.ULE(acc, z3.BitVecVal(span, W))


def lin_conc(arg: tuple, vals: List[int]) -> bool:
    terms, W, lo, span = arg
    M = (1 << W) - 1
    return ((sum(c * vals[li] for c, li in terms) - lo) & M) <= span


def side_sym(q: tuple, vals: List[Any], widths: List[int]):
    kind, li, arg = q
    if kind == "lin":
        return lin_sym(arg, vals, widths)
    if kind == "in":
        return or_([vals[li] == z3.BitVecVal(v, widths[li]) for v in arg])
    if kind == "ceq":
        vs, x, y = arg
        return z3.Implies(or_([vals[li] == z3.BitVecVal(v, widths[li]) for v in vs]), vals[x] == vals[y])
    return z3.ULE(vals[li], z3.BitVecVal(arg, widths[li]))


def side_conc(q: tuple, vals: List[int]) -> bool:
    kind, li, arg = q
    if kind == "lin":
        return lin_conc(arg, vals)
    if kind == "ceq":
        vs, x, y = arg
        return vals[li] not in vs or vals[x] == vals[y]
    return vals[li] in arg if kind == "in" else vals[li] <= arg


def derive_ceq(S: "Samples", maps: List[List[tuple]], na: int, skip, opt: "ProveOptions") -> List[tuple]:
    """"按阶段才相等"的候选：A 侧叶子 x 和 B 侧叶子 y 位宽相同、都是基底，样本里并不总相等，
    但只要某个取值很少的叶子 g（阶段变量）取某几个值，它们就总相等。
    每对 (x, y) 最多出一条：("ceq", g, (这几个值, x, y))，g 取"覆盖样本最多"的那个。

    典型情形：优化后的一边在用不到某个寄存器的阶段把它清零，另一边留着旧值。
    和别的候选一样，猜得对不对由求解器查；不对的会被反例样本自动缩小或去掉。
    """
    n = S.n
    full = (1 << n) - 1
    widths = S.widths
    base = [li for li, w in enumerate(widths) if li not in skip and is_identity(maps[li], li, w)]
    guards = [g for g in base if S.vals[g] is not None and 2 <= len(S.vals[g]) <= opt.in_set_max]
    xs = [li for li in base if li < na and widths[li] >= 2]
    ys = [li for li in base if li >= na and widths[li] >= 2]
    if not guards or not xs or not ys or len(xs) * len(ys) > 4096:
        return []
    gmask: Dict[Tuple[int, int], int] = {}
    for g in guards:
        sg = S.sig[g]
        for v in S.vals[g]:
            m = full
            for b in range(widths[g]):
                m &= sg[b] if (v >> b) & 1 else (sg[b] ^ full)
            gmask[(g, v)] = m
    out = []
    for y in ys:
        for x in xs:
            w = widths[x]
            if w != widths[y]:
                continue
            sx, sy = S.sig[x], S.sig[y]
            diff = 0
            for b in range(w):
                diff |= sx[b] ^ sy[b]
            if diff == 0:
                continue
            best = None
            for g in guards:
                if g == x or g == y:
                    continue
                good = tuple(sorted(v for v in S.vals[g] if gmask[(g, v)] and not (gmask[(g, v)] & diff)))
                if not good or len(good) == len(S.vals[g]):
                    continue
                support = 0
                for v in good:
                    support |= gmask[(g, v)]
                # 这些样本里 x 得有变化，不然只是"两边恰好都停在同一个值"
                if not any((sx[b] & support) not in (0, support) for b in range(w)):
                    continue
                key = (bin(support).count("1"), g < na)
                if best is None or key > best[0]:
                    best = (key, g, good)
            if best is not None:
                out.append(("ceq", best[1], (best[2], x, y)))
    return out


def derive_lin(S: "Samples", maps: List[List[tuple]], skip, lin_strikes: Dict[tuple, int],
               opt: "ProveOptions") -> List[tuple]:
    """算术关系的候选（第三轮用）。只在自己至少有一段基底位的叶子之间找（整个是别的叶子的拷贝的不要；
    按位关系已经把相等、取反、常数位吃掉了，剩下的叶子之间再看整体的算术关系）：

      1. 两个叶子的差或和是常数（模 2^W，W 取两者位宽的大者）：x - y = c、x + y = c；
      2. 三个叶子：x + y - z = c、x - y - z = c（读写指针和计数之类）；
      3. 两个叶子的大小顺序 x ≥ y，以及差落在样本里见过的最小区间 lo ≤ x - y ≤ hi
         （在 W+1 位上算，不会绕回）。

    每条写成 ("lin", -1, (((系数, 叶子), ...), W, lo, span))，含义是
    (Σ 系数·zext_W(叶子) - lo) mod 2^W ≤ span（无符号）。猜得对不对照样由求解器查；
    同一种关系被反例打掉 max_strikes 次以后不再出。
    """
    rows = S.row_list() if S.rows is not None else []
    if len(rows) < 2:
        return []
    widths = S.widths
    cand = []
    for li, w in enumerate(widths):
        # 叶子自己至少有一段位是基底（整个叶子只是别的叶子的拷贝、或者全是常数的不要）
        if li in skip or w < 2 or w > opt.arith_max_width or not any(p[0] == "v" and p[1] == li for p in maps[li]):
            continue
        nd = len({r[li] for r in rows})
        if nd >= 3:
            cand.append((-nd, li))
    cand.sort()
    pool = sorted(li for _, li in cand[:opt.arith_pool])
    if len(pool) < 2:
        return []
    cols = {li: [r[li] for r in rows] for li in pool}
    ndist = {li: -nd for nd, li in cand}
    eqs, triples, bands, ords = [], [], [], []

    def ok(key) -> bool:
        return lin_strikes.get(key, 0) < opt.max_strikes

    eq_pairs = set()
    for i, x in enumerate(pool):
        cx = cols[x]
        for y in pool[i + 1:]:
            cy = cols[y]
            W = max(widths[x], widths[y])
            M = (1 << W) - 1
            d0 = (cx[0] - cy[0]) & M
            if all(((a - b) & M) == d0 for a, b in zip(cx, cy)):
                key = (((1, x), (-1, y)), W, "eq")
                if ok(key):
                    eqs.append((key, d0, 0))
                eq_pairs.add((x, y))
                continue
            s0 = (cx[0] + cy[0]) & M
            if all(((a + b) & M) == s0 for a, b in zip(cx, cy)):
                key = (((1, x), (1, y)), W, "eq")
                if ok(key):
                    eqs.append((key, s0, 0))
                eq_pairs.add((x, y))
                continue
            if abs(widths[x] - widths[y]) > 1 or min(ndist[x], ndist[y]) < 4:
                continue
            diffs = [a - b for a, b in zip(cx, cy)]
            mn, mx = min(diffs), max(diffs)
            if mn < 0 < mx:
                continue
            hi_, lo_ = (x, y) if mn >= 0 else (y, x)
            if mn < 0:
                mn, mx = -mx, -mn
            W1 = W + 1
            terms = ((1, hi_), (-1, lo_))
            key = (terms, W1, "ord")
            if ok(key):
                ords.append((key, 0, M))
            if mx < M and (mn > 0 or mx - mn < M):
                key = (terms, W1, "band")
                if ok(key):
                    bands.append((key, mn, mx - mn))

    # 三个一组：按"相对第一个样本的变化量"建索引，配对查找
    tpool = pool[:opt.arith_triple_pool] if len(pool) > opt.arith_triple_pool else pool
    if len(tpool) >= 3:
        k = min(len(rows), 64)
        for W in sorted({widths[li] for li in tpool}):
            M = (1 << W) - 1
            mem = [li for li in tpool if widths[li] <= W]
            if len(mem) < 3:
                continue
            vec = {li: tuple((cols[li][j] - cols[li][0]) & M for j in range(k)) for li in mem}
            zero = tuple([0] * k)
            by_vec: Dict[tuple, List[int]] = {}
            for li in mem:
                if vec[li] != zero:
                    by_vec.setdefault(vec[li], []).append(li)
            for i, x in enumerate(mem):
                for y in mem[i + 1:]:
                    if max(widths[x], widths[y]) != W and all(widths[z] < W for z in mem):
                        continue
                    if (x, y) in eq_pairs:
                        continue
                    vx, vy = vec[x], vec[y]
                    for sy in (1, -1):
                        tgt = tuple((a + sy * b) & M for a, b in zip(vx, vy))
                        if tgt == zero:
                            continue
                        for z in by_vec.get(tgt, ()):
                            if z == x or z == y or max(widths[x], widths[y], widths[z]) != W:
                                continue
                            cz = cols[z]
                            cx, cy = cols[x], cols[y]
                            c0 = (cx[0] + sy * cy[0] - cz[0]) & M
                            if all(((a + sy * b - c) & M) == c0 for a, b, c in zip(cx, cy, cz)):
                                terms = tuple(sorted(((1, x), (sy, y), (-1, z)), key=lambda t: t[1]))
                                key = (terms, W, "eq")
                                if ok(key):
                                    triples.append((key, c0, 0))
    out, seen = [], set()
    for key, lo, span in eqs + triples + bands + ords:
        if key in seen:
            continue
        seen.add(key)
        out.append(("lin", -1, (key[0], key[1], lo, span)))
        if len(out) >= opt.arith_max:
            break
    return out


def leaf_families(J: Joint, min_size: int = 4, skip=()):
    """找出"同一个数组的各个元素"这样的叶子组。

    返回 (fam_of, members, member_at)：
      fam_of[叶子序号] = (组号, 下标元组)；members[组号] = [(叶子序号, 下标元组), ...]；
      member_at[(组号, 下标元组)] = 叶子序号。
    组的定义：同一侧、同一个状态元素、路径里"数组下标"以外的部分都相同。
    skip: 不参与的叶子（已经整个当数组项处理的大数组）。
    """
    groups: Dict[tuple, List[Tuple[int, tuple]]] = {}
    types = {(side, se.name): se.type for side in ("A", "B") for se in J.pkg[side].proc.state}
    for li, (side, elem, path, _w) in enumerate(J.all_leafs):
        if li in skip:
            continue
        t = types[(side, elem)]
        key, idx = [side, elem], []
        for p in path:
            if t[0] == "array":
                idx.append(p)
                key.append("*")
                t = t[1]
            else:
                key.append(p)
                t = t[1][p]
        if idx:
            groups.setdefault(tuple(key), []).append((li, tuple(idx)))
    fam_of, members, member_at = {}, [], {}
    for mem in groups.values():
        if len(mem) < min_size:
            continue
        fid = len(members)
        members.append(mem)
        for li, idx in mem:
            fam_of[li] = (fid, idx)
            member_at[(fid, idx)] = li
    return (fam_of, members, member_at) if members else None


def derive_side(S: Samples, maps: List[List[tuple]], strikes: List[int], opt: ProveOptions,
                skip=()) -> List[tuple]:
    out = []
    if not opt.side_candidates:
        return out
    seen_expr = set()
    for li, w in enumerate(S.widths):
        if strikes[li] >= opt.max_strikes or li in skip:
            continue
        pieces = maps[li]
        if all(p[0] == "c" for p in pieces):
            continue
        key = tuple(pieces)
        if key in seen_expr:      # 和前面某个叶子是同一个表达式，约束重复
            continue
        seen_expr.add(key)
        vs = S.vals[li]
        if vs is not None:
            if 1 < len(vs) < (1 << w):
                out.append(("in", li, tuple(sorted(vs))))
        elif w >= 2 and S.maxv[li] < (1 << w) - 1:
            lead_zero = pieces[0][1] if pieces[0][0] == "c" and pieces[0][2] == 0 else 0
            if S.maxv[li] != (1 << (w - lead_zero)) - 1:
                out.append(("ule", li, S.maxv[li]))
    return out


def _side_json(J: Joint, q: tuple) -> list:
    if q[0] == "lin":
        terms, W, lo, span = q[2]
        return ["lin", [[c, leaf_ref(J, li)] for c, li in terms], W, lo, span]
    if q[0] == "in":
        return ["in", leaf_ref(J, q[1]), list(q[2])]
    if q[0] == "ceq":
        vs, x, y = q[2]
        return ["ceq", leaf_ref(J, q[1]), list(vs), leaf_ref(J, x), leaf_ref(J, y)]
    return [q[0], leaf_ref(J, q[1]), q[2]]


# ================================================================ 主流程
def leaf_ref(J: Joint, li: int) -> list:
    side, elem, path, _ = J.all_leafs[li]
    return [side, elem, list(path)]


def build_cert(J: Joint, maps, side, widths, conflict_free, opt: ProveOptions, lemmas=None) -> dict:
    cmap = []
    for li, w in enumerate(widths):
        if is_identity(maps[li], li, w):
            continue
        ps = []
        for p in maps[li]:
            if p[0] == "c":
                ps.append(["c", p[1], p[2]])
            else:
                ps.append(["v", leaf_ref(J, p[1]), p[2], p[3], p[4]])
        cmap.append({"leaf": leaf_ref(J, li), "width": w, "pieces": ps})
    cside = [_side_json(J, q) for q in side]
    cert = {
        "format": CERT_FORMAT_LIN if any(q[0] == "lin" for q in side) else CERT_FORMAT,
        "a": {"sha256": J.pkg["A"].sha256, "proc": J.pkg["A"].proc.name},
        "b": {"sha256": J.pkg["B"].sha256, "proc": J.pkg["B"].proc.name},
        "mode": opt.mode,
        "obs_recv": opt.obs_recv,
        "map": cmap,
        "side": cside,
        "lemmas": [list(x) for x in (lemmas or [])],
        "conflict_free": conflict_free,
    }
    if opt.canon:
        cert["canon"] = True     # 复查时也把可对调运算的操作数排好（只影响式子的写法和快慢，不影响含义）
    if opt.uf:
        cert["uf"] = True        # 复查时也把宽乘除写成未解释函数（这样查过的结论对真正的乘除法同样成立）
    return cert


def prove(pa: ir.Package, pb: ir.Package, opt: ProveOptions) -> ProveResult:
    """证一次，没证出来时按情况换一种设置用剩下的时间再证：

    1. 大数组整个当数组项却没证出来：整数组只记"整个相等"，元素一级的细关系丢了，
       可能正好缺的就是它们。关掉整数组、回到逐元素的办法再证一次。
    2. 开着"数组按整体归纳"却得到"不变量推不出观测相等"：可能是归纳把关系放得太松了
       （放松是收不回来的），关掉它再证一次。

    以上是第一轮，合计不超过 budget。第一轮没证出来（不是"模拟就发现两边不同"）时再来第二轮
    （prove_second），另给 second_budget 这么多时间。第一轮证得出来的题不会走到第二轮，结果和以前完全一样。
    """
    from dataclasses import replace
    r = _first_round(pa, pb, opt)
    if r.verdict != "UNKNOWN" or not opt.second_round or opt.canon or opt.extended or opt.uf:
        return r
    t0 = time.time()
    b2 = opt.budget if opt.second_budget is None else opt.second_budget
    r2 = prove_second(pa, pb, replace(opt, budget=b2))
    r2.stats["second_round"] = {"first_reason": r.reason, "first_total_s": r.stats.get("total_s"),
                                "second_s": round(time.time() - t0, 2)}
    r2.stats["total_s"] = round((r.stats.get("total_s") or 0) + time.time() - t0, 2)
    if r2.verdict == "UNKNOWN":
        r2.reason = f"{r.reason}；第二轮：{r2.reason}"
    return r2


WIDE_ARITH_OPS = frozenset({"umul", "smul", "udiv", "sdiv", "umod", "smod", "umulp", "smulp"})


def has_wide_arith(pkg: ir.Package) -> bool:
    """这个包里（proc 本体和它调用的函数）有没有乘、除、取余。"""
    if any(n.op in WIDE_ARITH_OPS for n in pkg.proc.nodes.values()):
        return True
    return any(n.op in WIDE_ARITH_OPS for f in pkg.fns.values() for n in f.nodes.values())


def prove_second(pa: ir.Package, pb: ir.Package, opt: ProveOptions) -> ProveResult:
    """第二轮：在 opt.budget 之内，比第一轮多用四样手段。

    - canon：可对调运算的操作数排成固定次序（两边操作数对调过的式子变成同一个）；
    - extended：多猜一种关系——"某个阶段变量取这些值时，两边这个量相等"；
    - lemma_refine：中间对应点的候选被求解器举出反例时，把反例加进样本，一次打掉一批假候选；
    - uf：设计里有乘、除、取余时，先用一半时间把宽的乘除写成未解释函数来证。位级上证两个
      乘法器相等很慢，而优化前后做的通常是"同样的操作数做同一种运算"，只靠"同样的输入给出
      同样的输出"就够了。这样证出来的结论对真正的乘除法同样成立；证不出来不说明什么，
      用剩下的时间按精确语义再证。
    """
    from dataclasses import replace
    t0 = time.time()
    base = replace(opt, canon=True, extended=True, uf=False, lemma_refine=True, second_round=False)
    first = None
    if has_wide_arith(pa) or has_wide_arith(pb):
        r = _first_round(pa, pb, replace(base, uf=True, budget=opt.budget * 0.5))
        if r.verdict != "UNKNOWN":
            r.stats["uf"] = True
            return r
        first = {"reason": r.reason, "total_s": r.stats.get("total_s")}
    r = _first_round(pa, pb, replace(base, budget=max(1.0, opt.budget - (time.time() - t0))))
    if first is not None:
        r.stats["uf_try"] = first
        r.stats["total_s"] = round(time.time() - t0, 2)
        if r.verdict == "UNKNOWN":
            r.reason = f"未解释函数写法：{first['reason']}；精确写法：{r.reason}"
    return r


def prove_third(pa: ir.Package, pb: ir.Package, opt: ProveOptions) -> ProveResult:
    """第三轮：第二轮的全部设置，再加上"状态之间的算术关系"这类候选（见 derive_lin）。
    只在前两轮都证不出来、也没找到差异时才用，所以前两轮能定的题结果和以前完全一样。
    用到算术关系的证书格式号是 viaproc-cert/2。"""
    from dataclasses import replace
    r = prove_second(pa, pb, replace(opt, arith=True))
    r.stats["arith"] = True
    return r


def _first_round(pa: ir.Package, pb: ir.Package, opt: ProveOptions) -> ProveResult:
    from dataclasses import replace
    t0 = time.time()
    r = _prove_once(pa, pb, opt)
    left = opt.budget - (time.time() - t0)
    if (r.verdict == "UNKNOWN" and opt.arrays and r.stats.get("whole_arrays")
            and left > max(10.0, opt.budget * 0.1)):
        first = {"first_reason": r.reason, "first_total_s": r.stats.get("total_s")}
        opt = replace(opt, arrays=False, budget=left)
        r = _prove_once(pa, pb, opt)
        r.stats["whole_arrays_retry"] = first
        r.stats["total_s"] = round(time.time() - t0, 2)
        left = opt.budget - (time.time() - t0)
    if (r.verdict == "UNKNOWN" and opt.array_generalize and r.stats.get("array_families")
            and r.stats.get("prop_fail") and left > max(10.0, opt.budget * 0.1)):
        r2 = _prove_once(pa, pb, replace(opt, array_generalize=False, budget=left))
        r2.stats["array_generalize_retry"] = {"first_reason": r.reason, "first_total_s": r.stats.get("total_s")}
        if "whole_arrays_retry" in r.stats:
            r2.stats["whole_arrays_retry"] = r.stats["whole_arrays_retry"]
        r2.stats["total_s"] = round(time.time() - t0, 2)
        return r2
    return r


def _elem_terms(var, dims) -> List[Any]:
    """数组项的全部元素（行优先），每个是一串 select。"""
    out: List[Any] = []

    def rec(t, ds):
        iw = index_width(ds[0])
        for k in range(ds[0]):
            s = z3.Select(t, z3.BitVecVal(k, iw))
            if len(ds) == 1:
                out.append(s)
            else:
                rec(s, ds[1:])
    rec(var, list(dims))
    return out


def _elem_term(var, dims, e: int):
    """数组项的第 e 个元素（行优先）。"""
    idx = []
    for n in reversed(dims):
        idx.append(e % n)
        e //= n
    for n, k in zip(dims, reversed(idx)):
        var = z3.Select(var, z3.BitVecVal(k, index_width(n)))
    return var


def _prove_once(pa: ir.Package, pb: ir.Package, opt: ProveOptions) -> ProveResult:
    t0 = time.time()
    deadline = t0 + opt.budget
    rng = random.Random(opt.seed)
    J = Joint(pa, pb, opt.mode, opt.obs_recv, opt.canon, opt.uf)
    widths = [x[3] for x in J.all_leafs]
    na = len(J.leafs["A"])
    stats: Dict[str, Any] = {"leaves_a": na, "leaves_b": len(widths) - na,
                             "bits_a": sum(widths[:na]), "bits_b": sum(widths[na:])}

    # ---- 1. 随机模拟（一批批跑，直到按位分类的结果连续两批不再变，或用掉两成时间）
    js = JointSim(pa, pb)
    S = Samples(widths, opt.in_set_max)
    # 大数组：整个当一个数组项。whole 每项记着它在哪一侧、占哪些叶子、形状。
    whole: List[dict] = []
    if opt.arrays:
        for sd, base in (("A", 0), ("B", na)):
            for start, dims, ew in J.big_arrays(sd, opt.array_min):
                cnt = 1
                for n in dims:
                    cnt *= n
                whole.append({"side": sd, "local": start, "start": base + start, "dims": dims, "ew": ew, "cnt": cnt})
    whole_at: Dict[int, Tuple[int, int]] = {}     # 叶子 -> (whole 里的序号, 第几个元素)
    for fi, f in enumerate(whole):
        for e in range(f["cnt"]):
            whole_at[f["start"] + e] = (fi, e)
    use_arr = bool(whole)
    aufbv = use_arr or opt.uf        # 式子里有数组项或未解释函数时，求解器要换逻辑
    stats["whole_arrays"] = len(whole)
    families = leaf_families(J, skip=whole_at) if opt.array_generalize else None
    fam_leaves = (set(families[0]) if families else set()) | set(whole_at)
    stats["array_families"] = len(families[1]) if families else 0
    pool: List[List[int]] = []          # 留一些见过的状态，给"中间对应点"取样用
    sim_deadline = t0 + opt.budget * 0.2
    last_sig, stable, runs = None, 0, 0
    if opt.arith:
        S.enable_rows(opt.arith_rows, opt.seed)
    lin_strikes: Dict[tuple, int] = {}
    js.reset()
    S.add([js.leaves()], pin=1)         # 第一个样本必须是初始状态（取反关系以它为基准）
    while runs < opt.sim_max_runs:
        batch: List[List[int]] = []
        for _ in range(max(1, opt.runs // 3)):
            js.reset()
            d = js.run(rng, opt.steps, opt.mode, opt.obs_recv, batch)
            if d is not None:
                stats["sim_s"] = round(time.time() - t0, 3)
                return ProveResult("SIM_DIFF", reason=f"随机模拟第 {runs} 组第 {d['step']} 次激活 {d['what']} 不一样",
                                   sim_diff=d, stats=stats)
            runs += 1
            if time.time() > sim_deadline:
                break
        S.add(batch)
        pool.extend(rng.sample(batch, min(len(batch), 32)))
        _, mstat, _ = S.derive_map(families, whole)
        sig = (mstat["const_bits"], mstat["base_bits"])
        stable = stable + 1 if sig == last_sig else 0
        last_sig = sig
        if (stable >= 2 and runs >= opt.runs) or time.time() > sim_deadline:
            break
    stats["sim_s"] = round(time.time() - t0, 3)
    stats["sim_runs"] = runs
    stats["sim_samples"] = S.n

    # ---- 2. 反复剔除
    if use_arr:
        u: List[Any] = [None] * len(widths)
        for f in whole:
            f["var"] = J.be.arr_var(f"U.{f['side']}.{f['local']}", f["dims"], f["ew"])
            u[f["start"]:f["start"] + f["cnt"]] = _elem_terms(f["var"], f["dims"])
        for li, (s, e, p, w) in enumerate(J.all_leafs):
            if u[li] is None:
                u[li] = z3.BitVec(f"u.{s}.{e}{''.join('[%d]' % i for i in p)}", w)
        shapes = {sd: {f["local"]: (f["dims"], f["ew"]) for f in whole if f["side"] == sd} for sd in ("A", "B")}
    else:
        u = [z3.BitVec(f"u.{s}.{e}{''.join('[%d]' % i for i in p)}", w) for (s, e, p, w) in J.all_leafs]
    inputs, in_vars = J.fresh_inputs("0")

    def base_values(m) -> List[int]:
        """求解器模型里各个基底叶子的取值。"""
        if not use_arr:
            return [m(x) for x in u]
        uv = [0] * len(widths)
        for li, x in enumerate(u):
            if li not in whole_at:
                uv[li] = m(x)
        for f in whole:
            uv[f["start"]:f["start"] + f["cnt"]] = m.array(f["var"], f["dims"])
        return uv
    strikes = [0] * len(widths)
    rounds = n_cti = 0
    t_eval = t_solve = 0.0
    quota = opt.cti_per_round
    eng: Optional[LemmaEngine] = None

    def enable_lemmas():
        """启用中间对应点：在见过的状态上各配一组随机输入，记录两边每个节点的值。"""
        nonlocal eng
        eng = LemmaEngine(opt.lemma_timeout, opt.lemma_z3_slice, "both")
        eng.arrays = aufbv
        js.reset()
        picks = [js.leaves()] + rng.sample(pool, min(len(pool), max(0, opt.lemma_samples - 1)))
        for st in picks:
            js.set_leaves(st)
            js.step(js.random_inputs(rng), eng.ns.hook("A"), eng.ns.hook("B"))
            eng.ns.done()
        eng.refresh()
        if opt.lemma_refine:
            eng.on_sat = refine_lemmas
        stats["lemmas_on_at_round"] = rounds
        stats["lemmas_on_at_s"] = round(time.time() - t0, 2)

    def refine_lemmas(m, with_q: bool) -> bool:
        """对应点候选的反例：在反例的状态和输入上具体走一步，记下两边每个节点的值，刷新候选。
        只收满足当前附加约束的状态（不带约束查出来的反例可能不满足，那种不能用来否定"约束下才成立"的候选）。"""
        uv = base_values(m)
        pre = [apply_conc(maps[li], uv) for li in range(len(widths))]
        if not with_q and not all(side_conc(q, pre) for q in side):
            return False
        js.set_leaves(pre)
        js.step(inputs_from_model(J, in_vars, m), eng.ns.hook("A"), eng.ns.hook("B"))
        eng.ns.done()
        eng.refresh()
        return True

    def escalate() -> bool:
        """求解器超时了，还有没有更强的手段可换：先启用对应点，再放宽到"一个求解器证出来就用"。"""
        if opt.lemmas == "off" or deadline - time.time() <= 5:
            return False
        if eng is None:
            enable_lemmas()
            return True
        if eng.policy == "both" and eng.stats["unknown"]:
            eng.policy = "any"
            stats["lemma_any_at_round"] = rounds
            return True
        return False

    def give_up(reason: str) -> ProveResult:
        stats.update(rounds=rounds, ctis=n_cti, eval_s=round(t_eval, 2), solve_s=round(t_solve, 2),
                     total_s=round(time.time() - t0, 2), solver_calls=dict(SOLVE_STATS))
        if eng is not None:
            stats["lemma"] = dict(eng.stats)
        return ProveResult("UNKNOWN", reason=reason, stats=stats)

    if opt.lemmas == "on":
        enable_lemmas()
    while True:
        rounds += 1
        if rounds > opt.max_rounds:
            return give_up("剔除轮数超上限")
        maps, mstat, partners = S.derive_map(families, whole)
        side = derive_side(S, maps, strikes, opt, fam_leaves)
        if opt.extended:
            side += derive_ceq(S, maps, na, fam_leaves, opt)
        if opt.arith:
            side += derive_lin(S, maps, fam_leaves, lin_strikes, opt)
        te = time.time()
        if use_arr:
            s_terms = [None if li in whole_at else apply_sym(maps[li], u, widths) for li in range(len(widths))]
            arrs: Dict[str, Dict[int, SArr]] = {"A": {}, "B": {}}
            for fi, f in enumerate(whole):
                src = f if partners[fi] is None else whole[partners[fi]]
                arrs[f["side"]][f["local"]] = SArr(f["dims"], f["ew"], src["var"])
            st_a = J.state_from_terms("A", s_terms[:na], arrs["A"])
            st_b = J.state_from_terms("B", s_terms[na:], arrs["B"])
        else:
            s_terms = [apply_sym(maps[li], u, widths) for li in range(len(widths))]
            st_a, st_b = J.state_from_terms("A", s_terms[:na]), J.state_from_terms("B", s_terms[na:])
        q_pre = [side_sym(q, s_terms, widths) for q in side]
        if eng is not None:
            ra, rb, used = eng.step_pair(J, st_a, st_b, inputs, q_pre, deadline)
        else:
            ra, rb, used = J.step("A", st_a, inputs), J.step("B", st_b, inputs), []
        if use_arr:
            ta, aa = J.split_terms("A", ra.next_state, shapes["A"])
            tb, ab = J.split_terms("B", rb.next_state, shapes["B"])
            n_terms = ta + tb
            n_arr = [(aa if f["side"] == "A" else ab)[f["local"]] for f in whole]
            # 别的叶子的写法里引用了大数组的某个元素时，补上"下一个状态里这个元素"的项
            for li in range(len(widths)):
                if li in whole_at:
                    continue
                for p in maps[li]:
                    if p[0] == "v" and p[1] in whole_at and n_terms[p[1]] is None:
                        fi, e = whole_at[p[1]]
                        n_terms[p[1]] = _elem_term(n_arr[fi], whole[fi]["dims"], e)
        else:
            n_terms = J.leaf_terms("A", ra.next_state) + J.leaf_terms("B", rb.next_state)
        premise, prop, parts = J.formulas(ra, rb)
        viol = []
        for li, w in enumerate(widths):
            if li in whole_at or is_identity(maps[li], li, w):
                continue
            fx = apply_sym(maps[li], n_terms, widths)
            if not fx.eq(n_terms[li]):
                viol.append((("map", li), fx != n_terms[li]))
        for fi, gi in enumerate(partners):
            if gi is not None and not n_arr[fi].eq(n_arr[gi]):
                viol.append((("arr", fi), arr_diff(n_arr[fi], n_arr[gi], whole[fi]["dims"], f"n{fi}")))
        for qi, q in enumerate(side):
            viol.append((("side", qi), z3.Not(side_sym(q, n_terms, widths))))
        t_eval += time.time() - te
        new_samples: List[List[int]] = []
        timed_out = False
        remaining = viol
        hook_a = eng.ns.hook("A") if eng is not None else None
        hook_b = eng.ns.hook("B") if eng is not None else None
        for _ in range(quota):
            if not remaining:
                break
            left = deadline - time.time()
            if left <= 0:
                timed_out = True
                break
            ts = time.time()
            res, m = solve([premise] + q_pre + [or_([t for _, t in remaining])],
                           min(opt.query_timeout, left), arrays=aufbv)
            t_solve += time.time() - ts
            if res == "unsat":
                break
            if res == "unknown":
                timed_out = True
                break
            # 后继状态用具体模拟来算（不依赖具体是哪个求解器给的模型，顺带交叉检查符号语义）
            uv = base_values(m)
            pre = [apply_conc(maps[li], uv) for li in range(len(widths))]
            js.set_leaves(pre)
            js.step(inputs_from_model(J, in_vars, m), hook_a, hook_b)
            if eng is not None:
                eng.ns.done()
            post = js.leaves()
            n_cti += 1
            new_samples.append(post)
            if len(pool) < 4096:
                pool.append(post)
            keep = []
            for key, t in remaining:
                if key[0] == "map":
                    bad = apply_conc(maps[key[1]], post) != post[key[1]]
                elif key[0] == "arr":
                    f, g = whole[key[1]], whole[partners[key[1]]]
                    bad = (post[f["start"]:f["start"] + f["cnt"]] != post[g["start"]:g["start"] + g["cnt"]])
                else:
                    bad = not side_conc(side[key[1]], post)
                    q = side[key[1]]
                    if bad and q[0] == "lin":
                        terms, W = q[2][0], q[2][1]
                        tag = "eq" if q[2][3] == 0 else ("ord" if q[2][2] == 0 and q[2][3] == (1 << (W - 1)) - 1 else "band")
                        lk = (terms, W, tag)
                        lin_strikes[lk] = lin_strikes.get(lk, 0) + 1
                    elif bad and q[0] != "ceq":     # ceq 被打掉后会自己缩小，不用记次数
                        strikes[q[1]] += 1
                if not bad:
                    keep.append((key, t))
            if len(keep) == len(remaining):
                if opt.uf:    # 反例里未解释函数的取值和真正的乘除法对不上，换回真实语义后它不是反例
                    return give_up("写成未解释函数后得到的反例在真实的乘除法下不成立")
                return give_up("内部错误：反例没有打掉任何候选关系")   # 不该发生
            remaining = keep
        if len(new_samples) >= quota:
            quota = min(opt.cti_max, quota * 2)
        if timed_out and not new_samples:
            if escalate():
                continue
            return give_up("剔除阶段求解器超时或总时间用完")
        if new_samples:
            # 从反例的后继状态再往前模拟一小段，多拿些样本
            extra: List[List[int]] = list(new_samples)
            for post in new_samples:
                js.set_leaves(post)
                js.run(rng, opt.burst, opt.mode, opt.obs_recv, extra, record_first=False)
            S.add(extra, pin=len(new_samples))
            if eng is not None:
                eng.refresh()
            continue

        # ---- 3. 关系稳定了，查性质
        left = deadline - time.time()
        if left <= 0:
            return give_up("总时间用完（性质还没查）")
        ts = time.time()
        res, m = solve(q_pre + [z3.Not(prop)], min(opt.query_timeout * 4, left), arrays=aufbv)
        stats["prop_s"] = round(time.time() - ts, 2)
        if res == "unknown":
            if escalate():
                continue
            return give_up("查性质时求解器超时")
        if res == "sat":
            uv = base_values(m)
            js.set_leaves([apply_conc(maps[li], uv) for li in range(len(widths))])
            (sa, xa, oka), (sb, xb, okb) = js.step(inputs_from_model(J, in_vars, m))
            what, _ = compare_activation(sa, xa, oka, sb, xb, okb, opt.mode, opt.obs_recv)
            stats["prop_fail"] = what
            return give_up(f"找到的不变量推不出观测相等（{what}）")
        break

    stats.update(rounds=rounds, ctis=n_cti, samples=S.n, eval_s=round(t_eval, 2), solve_s=round(t_solve, 2),
                 side=len(side), lemmas=len(used), **mstat)
    if use_arr:
        stats["whole_equal"] = sum(1 for g in partners if g is not None)
    if eng is not None:
        stats["lemma"] = dict(eng.stats)
        stats["lemma_policy"] = eng.policy

    # ---- 4. 模型管不了的情况（同一通道一次激活多次收发等）是否不会发生
    conf = J.conflict_any(ra, rb)
    conflict_free: Any = True
    if conf:
        left = max(1.0, deadline - time.time())
        res, m = solve(q_pre + [premise, or_([c for _, c in conf])], min(opt.query_timeout, left), arrays=aufbv)
        if res == "sat":
            conflict_free = False
        elif res == "unknown":
            conflict_free = None
    stats["total_s"] = round(time.time() - t0, 2)
    stats["solver_calls"] = dict(SOLVE_STATS)
    cert = build_cert(J, maps, side, widths, conflict_free, opt, used)
    return ProveResult("EQUIVALENT", cert=cert, stats=stats)
