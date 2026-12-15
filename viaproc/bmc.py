"""找差异：从初始状态逐步展开，找两边观测不一样的第一次激活；以及反例的重放。

环境用"预先装好的队列"（和官方解释器 eval_proc_main 的用法一致）：
  - 通道里的值没被收走，下一次激活看到的还是它；
  - 只有非阻塞接收的通道可以"没数据"，而且一旦没数据就一直没数据（队列是事先装好的，不会中途再来）；
  - 有阻塞接收的通道总有数据。
这样找到的反例可以直接写成每个通道一串值，交给官方解释器重放。
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import z3

from . import ir, sim, xls
from .model import Joint, and_, b2bool, inputs_from_model, solve
from .sem import leaves, type_leaves
from .values import parse_xls_text, random_value, to_xls_text

CEX_FORMAT = "viaproc-cex/1"


@dataclass
class BmcOptions:
    mode: str = "ignore"
    obs_recv: bool = True
    depth: int = 12
    budget: float = 120.0
    query_timeout: float = 60.0


def _cex(pa, pb, mode, obs_recv, step, what, queues, source, chans, inputs=None) -> dict:
    return {
        "format": CEX_FORMAT,
        "a": {"sha256": pa.sha256, "proc": pa.proc.name},
        "b": {"sha256": pb.sha256, "proc": pb.proc.name},
        "mode": mode, "obs_recv": obs_recv, "source": source,
        "step": step, "what": what, "ticks": step + 1,
        "queues": {ch: [to_xls_text(chans[ch].type, v) for v in vals] for ch, vals in queues.items()},
        "free_inputs": inputs,
    }


def cex_queues(pa: ir.Package, cex: dict) -> Dict[str, List[Any]]:
    return {ch: [parse_xls_text(s) for s in vals] for ch, vals in cex["queues"].items()}


# ================================================================ 随机队列找差异（便宜，先试）
def fifo_random_search(pa: ir.Package, pb: ir.Package, mode: str, obs_recv: bool,
                       runs: int = 24, ticks: int = 24, seed: int = 7,
                       budget: Optional[float] = None, info: Optional[dict] = None) -> Optional[dict]:
    """budget: 最多花多少秒（至少跑完一组）；info 里回填实际跑了几组。"""
    rng = random.Random(seed)
    chans = pa.proc.channels
    t0 = time.time()
    for i in range(runs):
        if info is not None:
            info["runs_done"] = i
        if i and budget is not None and time.time() - t0 > budget:
            break
        qa = sim.random_queues(pa, ticks, rng)
        qb = sim.random_queues(pb, ticks, rng)
        queues = {ch: (qa[ch] if len(qa[ch]) >= len(qb.get(ch, [])) else qb[ch]) for ch in qa}
        r = sim.fifo_compare(pa, pb, queues, ticks, mode, obs_recv,
                             deadline=None if budget is None else t0 + budget, stop_at_first=True)
        if r["first_diff"] is not None:
            d = r["first_diff"]
            # 只留到出现差异为止要用到的输入（长模拟时队列可能有上万项）
            keep = d["step"] + 1
            queues = {ch: vals[:keep] for ch, vals in queues.items()}
            return _cex(pa, pb, mode, obs_recv, d["step"], [d["what"]], queues, "fifo-sim", chans)
    else:
        if info is not None:
            info["runs_done"] = runs
    return None


# ================================================================ 逐步展开
def bmc(pa: ir.Package, pb: ir.Package, opt: BmcOptions) -> dict:
    """返回 {"cex": dict 或 None, "depth_done": 已查完且确认没差异的激活次数, "reason": 停下原因}。"""
    t0 = time.time()
    deadline = t0 + opt.budget
    J = Joint(pa, pb, opt.mode, opt.obs_recv)
    chans = pa.proc.channels
    st = {"A": J.ev["A"].init_state(), "B": J.ev["B"].init_state()}
    path: List[Any] = []            # 之前各次激活的环境约束 + 性质成立
    ok_path: List[Any] = []         # 之前各次激活两边断言都成立（ignore 模式下优先找这种反例）
    hist = []                       # 每次激活: (inputs, vars, ra, rb)
    prev = None
    for k in range(opt.depth):
        inputs, vars_ = J.fresh_inputs(str(k))
        env = []
        for c in J.in_ch:
            data, valid = inputs[c.name]
            if valid is not None and c.name in J.blocking:
                env.append(valid == 1)
            if prev is None:
                continue
            pin, pra = prev
            pdata, pvalid = pin[c.name]
            consumed = b2bool(pra.recvs[c.name])
            same = and_([x.t == y.t for x, y in zip(leaves(data), leaves(pdata))])
            if valid is not None:
                env.append(z3.Implies(pvalid == 0, valid == 0))
                env.append(z3.Implies(z3.And(pvalid == 1, z3.Not(consumed)), z3.And(valid == 1, same)))
            else:
                env.append(z3.Implies(z3.Not(consumed), same))
        ra = J.step("A", st["A"], inputs)
        rb = J.step("B", st["B"], inputs)
        premise, prop, parts = J.formulas(ra, rb)
        hist.append((inputs, vars_))
        ok_now = z3.And(b2bool(ra.assert_ok), b2bool(rb.assert_ok))
        attempts = [path + env + [z3.Not(prop)]]
        if opt.mode == "ignore" and (ra.n_asserts or rb.n_asserts):
            attempts.insert(0, path + ok_path + env + [ok_now, z3.Not(prop)])
        for q in attempts:
            left = deadline - time.time()
            if left <= 0:
                return {"cex": None, "depth_done": k, "reason": "时间用完"}
            res, m = solve(q, min(opt.query_timeout, left))
            if res == "unknown":
                return {"cex": None, "depth_done": k, "reason": "求解器超时"}
            if res == "sat":
                # 用求解器给的输入做一遍具体模拟，还原每次激活收没收走，拼出每个通道的队列
                js = sim.JointSim(pa, pb)
                js.reset()
                queues: Dict[str, List[Any]] = {c.name: [] for c in J.in_ch}
                free_inputs = []
                what = None
                for j, (jin, jvars) in enumerate(hist):
                    ins = inputs_from_model(J, jvars, m)
                    (sa, xa, oka), (sb, xb, okb) = js.step(ins)
                    rec = {}
                    for c in J.in_ch:
                        py, v = ins[c.name]
                        rec[c.name] = [to_xls_text(c.type, py), v]
                        if v and (xa[c.name] or j == k):
                            queues[c.name].append(py)
                    free_inputs.append(rec)
                    if j == k:
                        what, _ = sim.compare_activation(sa, xa, oka, sb, xb, okb, opt.mode, opt.obs_recv)
                if what is None:
                    raise RuntimeError("内部错误：求解器给的反例在具体模拟上没有差异")
                cex = _cex(pa, pb, opt.mode, opt.obs_recv, k, [what], queues, "bmc", chans, free_inputs)
                return {"cex": cex, "depth_done": k, "reason": "找到差异"}
        path += env + [prop, premise]
        ok_path.append(ok_now)
        st = {"A": ra.next_state, "B": rb.next_state}
        prev = (inputs, ra)
    return {"cex": None, "depth_done": opt.depth, "reason": "到深度上限"}


# ================================================================ 重放
def replay(pa: ir.Package, pb: ir.Package, a_path: str, b_path: str, cex: dict,
           official: bool = True, extra_ticks: int = 0, pad_seed: int = 1) -> dict:
    """重放反例。先用自己的具体模拟，再用官方解释器。

    extra_ticks > 0 时在每个队列后面补随机值、多跑几次激活，用来看"只是收没收走不一样"
    这类差异后面会不会变成输出不一样。
    """
    mode, obs_recv = cex["mode"], cex["obs_recv"]
    queues = cex_queues(pa, cex)
    ticks = cex["ticks"] + extra_ticks
    if extra_ticks:
        rng = random.Random(pad_seed)
        for c in pa.proc.channels.values():
            if c.direction == "in":
                queues[c.name] = queues.get(c.name, []) + [random_value(c.type, rng) for _ in range(extra_ticks + 1)]
    r = sim.fifo_compare(pa, pb, queues, ticks, mode, obs_recv)
    out: Dict[str, Any] = {
        "ticks": ticks,
        "internal_first_diff": r["first_diff"],
        "internal_outputs_differ": r["outs_a"] != r["outs_b"] or r["stop_a"] != r["stop_b"],
        "internal_assert_seen": r["assert_seen"],
    }
    if official:
        oa, ea = xls.eval_proc(a_path, pa, queues, ticks)
        ob, eb = xls.eval_proc(b_path, pb, queues, ticks)
        out["official_a"] = "ok" if oa is not None else ea[:160]
        out["official_b"] = "ok" if ob is not None else eb[:160]
        if oa is not None and ob is not None:
            out["official_outputs_differ"] = oa != ob
            diff_ch = [ch for ch in oa if oa[ch] != ob.get(ch)]
            out["official_diff_channels"] = diff_ch
            if diff_ch:
                ch = diff_ch[0]
                la, lb = oa[ch], ob[ch]
                i = next((i for i, (x, y) in enumerate(zip(la, lb)) if x != y), min(len(la), len(lb)))
                t = pa.proc.channels[ch].type
                out["official_first_diff"] = {
                    "channel": ch, "index": i,
                    "a": to_xls_text(t, la[i]) if i < len(la) else "(没有)",
                    "b": to_xls_text(t, lb[i]) if i < len(lb) else "(没有)",
                    "len_a": len(la), "len_b": len(lb)}
        else:
            # 至少一边报错（断言失败或死锁）：两边报错情况不同也是官方解释器上看得见的差异
            out["official_outputs_differ"] = (oa is None) != (ob is None)
    return out


def free_replay(pa: ir.Package, pb: ir.Package, cex: dict) -> Optional[dict]:
    """按反例里每次激活的输入（不走队列）重放，返回第一次差异。"""
    if not cex.get("free_inputs"):
        return None
    js = sim.JointSim(pa, pb)
    js.reset()
    chans = pa.proc.channels
    for t, rec in enumerate(cex["free_inputs"]):
        ins = {ch: (parse_xls_text(txt), v) for ch, (txt, v) in rec.items()}
        (sa, ra, oka), (sb, rb, okb) = js.step(ins)
        what, stop = sim.compare_activation(sa, ra, oka, sb, rb, okb, cex["mode"], cex["obs_recv"])
        if what:
            return {"step": t, "what": what}
        if stop:
            return None
    return None
