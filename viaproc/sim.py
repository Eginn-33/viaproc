"""具体数值模拟。

两种环境：
  free  —— 每次激活每个通道给一个全新的随机值（和证明用的环境一致）；
  fifo  —— 每个通道一个队列，没被消费的值下次还在队头（和官方解释器一致）。
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from . import ir
from .sem import Bits, Concrete, Evaluator, build_from_leaves, leaves, nonblocking_channels
from .values import random_value, val_to_py


@dataclass
class Trace:
    states: List[List[int]]              # 每步开始时的状态叶子值
    sends: List[Dict[str, Optional[Any]]]  # 每步各发送通道：None 表示没发，否则是数据
    recvs: List[Dict[str, int]]
    ok: List[int]
    multi_io: bool = False


class Sim:
    def __init__(self, pkg: ir.Package):
        self.pkg = pkg
        self.ev = Evaluator(Concrete(), pkg)
        self.nb = set(nonblocking_channels(pkg))
        self.in_ch = [c for c in pkg.proc.channels.values() if c.direction == "in"]
        self.out_ch = [c for c in pkg.proc.channels.values() if c.direction == "out"]
        # 同一通道上有多个收/发节点时，记录下来（同一次激活里多次触发属于范围外）
        self.reset()

    def reset(self):
        self.state = self.ev.init_state()

    def state_leaves(self) -> List[int]:
        out = []
        for se in self.pkg.proc.state:
            out += [b.t for b in leaves(self.state[se.name])]
        return out

    def set_state_leaves(self, vals: List[int]):
        it = iter(vals)
        self.state = {se.name: build_from_leaves(se.type, it) for se in self.pkg.proc.state}

    def step(self, inputs_py: Dict[str, Tuple[Any, int]], hook=None):
        """inputs_py: 通道 -> (数据的 Python 值, valid 0/1)。返回 (sends, recvs, ok)。"""
        ins = {}
        for c in self.in_ch:
            data, valid = inputs_py[c.name]
            ins[c.name] = (self.ev.lit(c.type, data), valid if c.name in self.nb else None)
        r = self.ev.step(self.state, ins, hook)
        self.state = r.next_state
        sends = {}
        for c in self.out_ch:
            fired, data = r.sends[c.name]
            sends[c.name] = val_to_py(data) if fired else None
        return sends, dict(r.recvs), r.assert_ok


def run_fifo(pkg: ir.Package, queues: Dict[str, List[Any]], ticks: int):
    """队列环境下跑 ticks 次激活。返回 ({发送通道: [值...]}, 停下原因)。

    停下原因：False 正常跑完；"stall" 阻塞接收没数据；"assert" 断言失败。

    阻塞接收遇到空队列时官方解释器会报死锁；这里遇到就停，返回 stalled=True。
    """
    sim = Sim(pkg)
    q = {k: list(v) for k, v in queues.items()}
    outs: Dict[str, List[Any]] = {c.name: [] for c in sim.out_ch}
    blocking_ch = set()
    for n in pkg.proc.nodes.values():
        if n.op == "receive" and n.attrs.get("blocking", "true") != "false":
            blocking_ch.add(n.attrs["channel"])
    for _ in range(ticks):
        ins = {}
        for c in sim.in_ch:
            qq = q.get(c.name, [])
            if qq:
                ins[c.name] = (qq[0], 1)
            else:
                ins[c.name] = (_zero_py(c.type), 0)
        saved = sim.state
        sends, recvs, ok = sim.step(ins)
        if not ok:
            return outs, "assert"
        # 阻塞接收想收但队列空：这次激活不算
        for c in sim.in_ch:
            if recvs[c.name] and not q.get(c.name) and c.name in blocking_ch:
                sim.state = saved
                return outs, "stall"
        for c in sim.in_ch:
            if recvs[c.name] and q.get(c.name):
                q[c.name].pop(0)
        for name, v in sends.items():
            if v is not None:
                outs[name].append(v)
    return outs, False


def _zero_py(t: ir.Type):
    k = t[0]
    if k == "bits":
        return 0
    if k == "token":
        return None
    if k == "tuple":
        return [_zero_py(x) for x in t[1]]
    return [_zero_py(t[1]) for _ in range(t[2])]


def random_queues(pkg: ir.Package, ticks: int, rng: random.Random) -> Dict[str, List[Any]]:
    nb = set(nonblocking_channels(pkg))
    blocking_ch = set()
    for n in pkg.proc.nodes.values():
        if n.op == "receive" and n.attrs.get("blocking", "true") != "false":
            blocking_ch.add(n.attrs["channel"])
    out = {}
    for c in pkg.proc.channels.values():
        if c.direction != "in":
            continue
        if c.name in nb and c.name not in blocking_ch:
            n = rng.randrange(0, ticks + 1)   # 故意给不够，后面读到"没数据"
        else:
            n = ticks
        out[c.name] = [random_value(c.type, rng) for _ in range(n)]
    return out


# ================================================================ 两边一起跑
def _blocking_channels(pkg: ir.Package) -> set:
    out = set()
    for n in pkg.proc.nodes.values():
        if n.op == "receive" and n.attrs.get("blocking", "true") != "false":
            out.add(n.attrs["channel"])
    return out


def compare_activation(sa, ra, oka, sb, rb, okb, mode: str, obs_recv: bool):
    """比较同一次激活两边的观测。

    返回 (差异标签或 None, 是否到此为止)。"到此为止"指断言不成立、后面不再比较。
    """
    if mode == "assume":
        if not (oka and okb):
            return None, True
    elif mode == "strict":
        if bool(oka) != bool(okb):
            return "assert_ok", True
        if not oka:
            return None, True
    for ch in sa:
        if (sa[ch] is None) != (sb[ch] is None):
            return f"send_fired:{ch}", False
        if sa[ch] != sb[ch]:
            return f"send_data:{ch}", False
    if obs_recv:
        for ch in ra:
            if bool(ra[ch]) != bool(rb[ch]):
                return f"recv:{ch}", False
    return None, False


class JointSim:
    """两边吃同样输入的具体模拟（自由环境：每次激活每个通道一个全新的值）。"""

    def __init__(self, pa: ir.Package, pb: ir.Package):
        self.a, self.b = Sim(pa), Sim(pb)
        self.in_ch = self.a.in_ch
        self.na = len(self.a.state_leaves())

    def reset(self):
        self.a.reset()
        self.b.reset()

    def leaves(self) -> List[int]:
        return self.a.state_leaves() + self.b.state_leaves()

    def set_leaves(self, vals: List[int]):
        self.a.set_state_leaves(vals[:self.na])
        self.b.set_state_leaves(vals[self.na:])

    def random_inputs(self, rng: random.Random):
        return {c.name: (random_value(c.type, rng), 1 if rng.random() < 0.75 else 0) for c in self.in_ch}

    def step(self, ins, hook_a=None, hook_b=None):
        sa, ra, oka = self.a.step(ins, hook_a)
        sb, rb, okb = self.b.step(ins, hook_b)
        return (sa, ra, oka), (sb, rb, okb)

    def run(self, rng: random.Random, steps: int, mode: str, obs_recv: bool, samples: List[List[int]],
            record_first: bool = True):
        """从当前状态跑 steps 次，把每次激活后的状态追加进 samples。

        返回 None 或差异描述 {"step", "what", "inputs"}。
        """
        if record_first:
            samples.append(self.leaves())
        history = []
        for t in range(steps):
            ins = self.random_inputs(rng)
            history.append(ins)
            (sa, ra, oka), (sb, rb, okb) = self.step(ins)
            what, stop = compare_activation(sa, ra, oka, sb, rb, okb, mode, obs_recv)
            if what:
                return {"step": t, "what": what, "inputs": history}
            if stop:
                return None
            samples.append(self.leaves())
        return None


class _FifoSide:
    def __init__(self, pkg: ir.Package, queues: Dict[str, List[Any]]):
        self.sim = Sim(pkg)
        self.q = {c.name: list(queues.get(c.name, [])) for c in self.sim.in_ch}
        self.blocking = _blocking_channels(pkg)
        self.outs: Dict[str, List[Any]] = {c.name: [] for c in self.sim.out_ch}
        self.stopped: Any = False      # False | "stall" | "assert"
        self.assert_seen = False

    def tick(self, abort_on_assert: bool):
        """跑一次激活。返回 (sends, recvs, ok)，停了就返回 None。"""
        if self.stopped:
            return None
        sim = self.sim
        ins = {}
        for c in sim.in_ch:
            qq = self.q[c.name]
            ins[c.name] = (qq[0], 1) if qq else (_zero_py(c.type), 0)
        saved = sim.state
        sends, recvs, ok = sim.step(ins)
        for c in sim.in_ch:
            if recvs[c.name] and not self.q[c.name] and c.name in self.blocking:
                sim.state = saved
                self.stopped = "stall"
                return None
        if not ok:
            self.assert_seen = True
            if abort_on_assert:
                sim.state = saved
                self.stopped = "assert"
                return sends, recvs, ok
        for c in sim.in_ch:
            if recvs[c.name] and self.q[c.name]:
                self.q[c.name].pop(0)
        for name, v in sends.items():
            if v is not None:
                self.outs[name].append(v)
        return sends, recvs, ok


def fifo_compare(pa: ir.Package, pb: ir.Package, queues: Dict[str, List[Any]], ticks: int,
                 mode: str = "ignore", obs_recv: bool = True,
                 deadline: Optional[float] = None, stop_at_first: bool = False):
    """队列环境下两边各跑 ticks 次激活（各自带自己的队列），逐次比较观测。

    deadline: 到这个时刻（time.time()）还没跑完就提前收工；stop_at_first: 找到第一处不同就停。

    返回 dict:
      first_diff: None 或 {"step", "what"}（第一次不一样的激活）
      outs_a / outs_b: 各发送通道最终的输出序列
      stop_a / stop_b: False | "stall" | "assert"
      assert_seen: 任一边出现过断言不成立
    """
    abort = mode != "ignore"
    a, b = _FifoSide(pa, queues), _FifoSide(pb, queues)
    first = None
    for t in range(ticks):
        if first is not None and stop_at_first:
            break
        if deadline is not None and (t & 15) == 0 and time.time() > deadline:
            break
        ra, rb = a.tick(abort), b.tick(abort)
        if ra is None or rb is None:
            if first is None and (a.stopped == "stall") != (b.stopped == "stall"):
                first = {"step": t, "what": "stall"}
            break
        if first is None:
            what, stop = compare_activation(ra[0], ra[1], ra[2], rb[0], rb[1], rb[2], mode, obs_recv)
            if what:
                first = {"step": t, "what": what}
            if stop:
                break
        if a.stopped or b.stopped:
            break
    return {"first_diff": first, "outs_a": a.outs, "outs_b": b.outs,
            "stop_a": a.stopped, "stop_b": b.stopped,
            "assert_seen": a.assert_seen or b.assert_seen}
