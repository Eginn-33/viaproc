"""中间对应点（lemma）：两边内部"值总是相同"的节点。

为什么要它：优化器常做局部改写（比如把 sel 换成 and/sign_ext 的组合），两边状态和输出的
式子不再长得一样，里面又夹着乘法器之类的大块头，整题丢给求解器会超时。
但两边绝大多数内部节点的值其实是相同的。把这些"对应点"一个个单独证掉（每个都很小），
证完就把 B 的这个节点直接换成 A 的式子，后面的计算在求解器眼里就变回同一个式子了。

找法：在若干组（状态, 随机输入）上做具体求值，记录两边每个节点的值；
      值序列相同、且不是常数的 B 节点和 A 节点配成候选。
用法：符号求值 B 时，遇到候选节点就证 "Q(f(u)) → b == a"，证出来就替换并记一条 lemma。

这里的代码不需要被信任：用到的每一条 lemma 都写进证书，由 check.py 按同样的顺序逐条
用两个求解器重证后才做替换。这里出错的后果只会是证不出来，不会是错证。
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Tuple

import z3

from .model import Joint, or_, solve_both_model
from .sem import leaves, replace_leaves

# 这些节点不拿来配对：没有值可比，或者值就是输入/状态本身。
SKIP_OPS = frozenset({
    "literal", "param", "receive", "send", "next_value", "state_read",
    "assert", "trace", "cover", "after_all", "min_delay",
})
MAX_LEAVES = 1024        # 叶子太多的值（大数组整体）不配对
MAX_ALTS = 4             # 一个 B 节点最多试几个 A 候选


class NodeSamples:
    """记录两边每个节点在各个样本上的具体值。"""

    def __init__(self):
        self.rec: Dict[str, Dict[str, Tuple[tuple, List[tuple]]]] = {"A": {}, "B": {}}
        self.order: Dict[str, List[str]] = {"A": [], "B": []}
        self.ops: Dict[str, Dict[str, str]] = {"A": {}, "B": {}}
        self.n = 0

    def hook(self, side: str):
        rec, order, ops, first = self.rec[side], self.order[side], self.ops[side], self.n == 0

        def h(key, node, v):
            if node.op in SKIP_OPS:
                return v
            e = rec.get(key)
            if e is None:
                if not first:
                    return v
                ls = leaves(v)
                if not ls or len(ls) > MAX_LEAVES:
                    return v
                e = rec[key] = (tuple(b.w for b in ls), [])
                order.append(key)
                ops[key] = node.op
            else:
                ls = leaves(v)
            e[1].append(tuple(b.t for b in ls))
            return v
        return h

    def done(self):
        self.n += 1

    def candidates(self) -> Dict[str, List[str]]:
        """{B 节点 key: [A 节点 key, ...]}，同一种操作的排前面，其次按求值顺序。"""
        n = self.n
        sig_a: Dict[tuple, List[str]] = {}
        for key in self.order["A"]:
            widths, vals = self.rec["A"][key]
            if len(vals) != n or _constant(vals):
                continue
            sig_a.setdefault((widths, tuple(vals)), []).append(key)
        out: Dict[str, List[str]] = {}
        ops_a, ops_b = self.ops["A"], self.ops["B"]
        for key in self.order["B"]:
            widths, vals = self.rec["B"][key]
            if len(vals) != n or _constant(vals):
                continue
            lst = sig_a.get((widths, tuple(vals)))
            if lst:
                op = ops_b[key]
                out[key] = sorted(lst, key=lambda k: ops_a[k] != op)[:MAX_ALTS]
        return out


def _constant(vals: List[tuple]) -> bool:
    v0 = vals[0]
    return all(v == v0 for v in vals)


class LemmaEngine:
    """policy:
      "both" —— 两个求解器都在短时间内证出来的对应点才用（这样证书复查时两个求解器都过得去）；
      "any"  —— 有一个证出来就用（更能证，但证书里这几条可能只有一个求解器能确认）。
    """

    def __init__(self, timeout: float = 4.0, z3_slice: float = 1.5, policy: str = "both"):
        self.ns = NodeSamples()
        self.timeout, self.z3_slice, self.policy = timeout, z3_slice, policy
        self.arrays = False      # 式子里有整数组项时由调用方设成 True（换求解器逻辑）
        # 可选：某个候选被求解器举出反例时调用 on_sat(取值函数, 这次查询带没带附加约束)。调用方可以拿这个
        # 反例再做一次具体求值、加进样本——一个反例往往能同时打掉一大批"碰巧在样本上相同"的假候选。
        # 返回 True 表示样本加进去了（候选表随之刷新）。
        self.on_sat = None
        self.cands: Dict[str, List[str]] = {}
        self.need_a: set = set()
        self.cache: Dict[tuple, Tuple[str, Any]] = {}   # 值里顺带存着表达式，防止 z3 回收后 id 被复用
        self.black: set = set()
        self.stats = {"candidates": 0, "same": 0, "proved": 0, "proved_by_one": 0, "sat": 0, "unknown": 0,
                      "queries": 0, "cache_hits": 0, "time_s": 0.0, "refined": 0}

    def refresh(self):
        self.cands = self.ns.candidates()
        self.need_a = {a for lst in self.cands.values() for a in lst}
        self.stats["candidates"] = len(self.cands)

    def step_pair(self, J: Joint, state_a, state_b, inputs, q_pre: List[Any], deadline: float):
        """两边各求值一次；B 的候选节点证得动就换成 A 的式子。返回 (ra, rb, 用到的 lemma 清单)。"""
        avals: Dict[str, Any] = {}
        need, black = self.need_a, self.black

        def ha(key, node, v):
            if key in need:
                avals[key] = v
            return v

        ra = J.step("A", state_a, inputs, ha)
        used: List[List[str]] = []

        def hb(key, node, v):
            alts = self.cands.get(key)       # 每次现取：on_sat 可能中途刷新了候选表
            if not alts:
                return v
            lb = leaves(v)
            for a_key in alts:
                av = avals.get(a_key)
                if av is None:
                    continue
                la = leaves(av)
                if len(la) != len(lb) or any(x.w != y.w for x, y in zip(la, lb)):
                    continue
                diff = [(x.t, y.t) for x, y in zip(la, lb) if not x.t.eq(y.t)]
                if not diff:
                    self.stats["same"] += 1      # 已经是同一个式子，不用证也不用换
                    return v
                if (a_key, key) in black:
                    continue
                r = self._prove(diff, q_pre, deadline)
                if r == "unsat" or (r == "unsat1" and self.policy == "any"):
                    self.stats["proved" if r == "unsat" else "proved_by_one"] += 1
                    used.append([a_key, key])
                    return replace_leaves(v, iter([x.t for x in la]))
                if r == "sat":
                    self.stats["sat"] += 1
                    black.add((a_key, key))
                elif r == "unknown" or (r == "unsat1" and self.policy == "both"):
                    self.stats["unknown"] += 1
                    if r == "unknown":
                        black.add((a_key, key))
            return v

        rb = J.step("B", state_b, inputs, hb)
        return ra, rb, used

    def _prove(self, diff, q_pre: List[Any], deadline: float) -> str:
        k0 = (tuple(x.get_id() for x, _ in diff), tuple(y.get_id() for _, y in diff))
        hit = self.cache.get(k0)
        goal = or_([x != y for x, y in diff])
        if hit is None:
            r = self._query([goal], deadline, False)
            if r == "skip":
                return r
            self.cache[k0] = hit = (r, diff)
        else:
            self.stats["cache_hits"] += 1
        if hit[0] != "sat" or not q_pre:
            return hit[0]
        # 不带前提时不成立：带上附加约束 Q 再试一次
        kq = k0 + (tuple(q.get_id() for q in q_pre),)
        hit = self.cache.get(kq)
        if hit is None:
            r = self._query(list(q_pre) + [goal], deadline, True)
            if r == "skip":
                return r
            self.cache[kq] = hit = (r, (diff, list(q_pre)))
        else:
            self.stats["cache_hits"] += 1
        return hit[0]

    def _query(self, assertions, deadline: float, with_q: bool) -> str:
        left = deadline - time.time()
        if left <= 0.2:
            return "skip"
        t = time.time()
        res, get = solve_both_model(assertions, min(self.z3_slice, left), min(self.timeout, left), self.arrays)
        self.stats["queries"] += 1
        if res == "sat" and self.on_sat is not None and self.on_sat(get, with_q):
            self.stats["refined"] += 1
        self.stats["time_s"] = round(self.stats["time_s"] + time.time() - t, 3)
        return res
