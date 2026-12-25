#!/usr/bin/env python3
"""多 proc 包的负例：把优化后的整个网络 IR 改坏一处，看 ViaProc 会不会把改坏的说成等价。

  python scripts/net_mutants.py <语料目录> <网络结果目录> <输出 jsonl> [--per-pair 5] [--ticks 64] [--sets 4]

对 <网络结果目录>/pairs*.jsonl 里判等价的每个多 proc 包：用 mutate.mutants 在 opt.ir 上造若干改动
（同 `viaproc mutants`），官方 opt_main 不收的算无效负例跳过。每个有效负例：

  1. ViaProc 判一次（原始 IR 对 改坏的 IR）。网络的结论只有 EQUIVALENT 或 UNKNOWN（见 net.py）。
  2. 官方解释器 eval_proc_main 直接跑两个完整的网络：top 的每个输入通道放同一串随机数据，
     比较各输出通道的输出序列；--sets 组输入（ViaProc 判等价的用 --sets-eq 组），每组 --ticks 次。

eval_proc_main 跑完要打印每个 proc 的状态，遇到没被实例化或被实例化了好几次的 proc 就异常退出（rc=-6）。
所以先用 flat_text 把网络改写成「每个实例一份 proc」再交给它：没用到的 proc 去掉，其余只改 proc 名和节点编号。
一组输入让某一边中途停下时先看原因（见 official_run）：断言停下的，比两边停下之前的输出，另外两边去掉断言再
完整比一遍（official_noassert，只说明 ignore 模式下的结论）；一边死锁而另一边没有，算不同；超时、异常退出的那组
记 errors，不算比过。每个负例还记 reach：改动的值顺着数据依赖能到哪些收发、状态、断言。

要看的是：ViaProc 判等价的负例里，官方解释器有没有跑出不同（应当是 0），以及有几条真的比到了输出。
已经跑过的（输出文件里有的）跳过。

  python scripts/net_mutants.py <语料目录> <网络结果目录> <新输出> --recheck <旧输出>

--recheck：结论沿用旧输出里的，只重做第 2 步（负例由种子确定，按 desc 核对是同一个）。
--originals：不造负例，对判等价的包本身（raw.ir 对 opt.ir）做第 2 步，每个包 --sets-eq 组输入。
"""
import argparse
import json
import random
import re
import sys
import tempfile
import os
from pathlib import Path
from types import SimpleNamespace

sys.setrecursionlimit(100000)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from viaproc import ir, mutate, net, xls  # noqa: E402
from viaproc.run import Options, analyze  # noqa: E402
from viaproc.values import random_value  # noqa: E402


def top_pkg(text: str):
    """eval_proc 只用到 proc.channels：按 top 的接口通道造一个。"""
    p = net.parse(text)
    chans = {n: ir.Channel(n, ir.parse_type(t), d) for n, t, d in p.procs[p.top].iface}
    return SimpleNamespace(proc=SimpleNamespace(channels=chans))


_STR = re.compile(r'("(?:[^"\\]|\\.)*")')


def _renumber(line: str, off: int) -> str:
    """一行里的节点编号都加 off（id=N 和 名字.N），字符串里的不动。"""
    parts = _STR.split(line)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"\bid=(\d+)", lambda m: f"id={int(m.group(1)) + off}", parts[i])
        parts[i] = re.sub(r"\b([A-Za-z_]\w*)\.(\d+)\b", lambda m: f"{m.group(1)}.{int(m.group(2)) + off}", parts[i])
    return "".join(parts)


def flat_text(text: str) -> str:
    """同一个网络，改写成每个实例一份自己的 proc（见文件开头）。"""
    pkg = net.parse(text)
    step = 1 + max(int(x) for x in re.findall(r"\bid=(\d+)", text))
    out, count = [], 0

    def rec(name: str) -> str:
        nonlocal count
        pb = pkg.procs[name]
        k, count = count, count + 1
        new = name if pb.is_top else f"{name}__viaproc_i{k}"
        body = []
        for line in pb.lines[1:]:
            if net.INST_RE.match(line.strip()):
                child = re.search(r"\bproc=(\w+)", line).group(1)
                line = re.sub(r"\bproc=\w+", f"proc={rec(child)}", line)
            else:
                line = _renumber(line, k * step)
            body.append(line)
        head = re.sub(r"^((?:top\s+)?proc\s+)\w+", lambda m: m.group(1) + new, pb.lines[0])
        out.append([head] + body)
        return new

    rec(pkg.top)
    fns = [[_renumber(x, (count + i) * step) for x in f] for i, f in enumerate(pkg.fns)]
    return "\n".join(["\n".join(pkg.header), ""] + ["\n".join(f) + "\n" for f in fns + out])


def drop_asserts(text: str) -> str:
    """把 assert 节点换成只传 token 的 after_all（ViaProc 默认的 ignore 模式本来就不看断言）。"""
    out = []
    for line in text.splitlines():
        m = re.match(r"^(\s*)([\w.]+): token = assert\((.*)\)\s*$", line)
        if m:
            nid, tok = re.search(r"\bid=(\d+)", line).group(1), m.group(3).split(",")[0]
            name = f"after_all.{nid}" if re.fullmatch(r"assert\.\d+", m.group(2)) else m.group(2)
            line = f"{m.group(1)}{name}: token = after_all({tok}, id={nid})"
        out.append(line)
    return re.sub(r"\bassert\.(\d+)\b", r"after_all.\1", "\n".join(out)) + "\n"


def stop_kind(err: str) -> str:
    """官方解释器的报错归成三类：assert 断言失败、deadlock 网络死锁、error 其他（超时、异常退出等）。"""
    if "Assertion failure" in err:
        return "assert"
    return "deadlock" if "deadlock" in err else "error"


class Side:
    """一边的网络在一组输入上最多能跑完几次激活（≤ ticks），为什么停。解释器是确定的，
    能跑完 n 次就能跑完更少的次数，所以用折半查找；出了 error 就不再试。"""

    def __init__(self, path: str, pkg, queues, ticks: int):
        self.run = lambda n: xls.eval_proc(path, pkg, queues, n)
        self.outs = {}
        self.done, self.kind, self.err = ticks, "", ""
        out, err = self.run(ticks)
        if out is not None:
            self.outs[ticks] = out
            return
        lo, hi = 0, ticks                       # 跑得完 lo 次，跑不完 hi 次；err 总是跑 hi 次时的报错
        while hi - lo > 1 and stop_kind(err) != "error":
            n = (lo + hi) // 2
            out, e = self.run(n)
            if out is not None:
                lo, self.outs[n] = n, out
            else:
                hi, err = n, e
        self.kind, self.err = stop_kind(err), err
        self.done = 0 if self.kind == "error" else lo

    def at(self, n: int):
        if n not in self.outs:
            out, err = self.run(n)
            if out is None:
                raise RuntimeError(f"官方解释器跑得完 {self.done} 次却跑不完 {n} 次: {err}")
            self.outs[n] = out
        return self.outs[n]


def official_run(a_text: str, b_text: str, pkg, ticks: int, sets: int, seed: int) -> dict:
    """官方解释器跑两个完整网络，比 top 的输出通道。

    每组输入先求出两边各能跑完几次激活、为什么停，然后：
      - 有一边是 error（超时、异常退出）：这组不算比过，记进 errors；
      - 一边死锁，另一边跑得比它远：不同；
      - 否则比两边都跑得完的那么多次激活的输出（断言停下的那边之后的不比；0 次的记进 empty）。
    返回 {"diff": True/False/None（一组都没比成）, "note", "sets": 比过的组数, "full": 其中跑满的,
          "ticks": 比过的各组的激活次数, "values": 输出通道上比过的值, "empty", "errors",
          "left_same": 内部通道里剩下的数据两边是否也一样, "stops": [[组号, A 停在第几次, 原因, B 停在第几次, 原因], ...]}。
    找到不同就停，后面的组不跑。
    """
    rng = random.Random(seed)
    chans = pkg.proc.channels
    ins = [c for c in chans.values() if c.direction == "in"]
    outs = [c.name for c in chans.values() if c.direction == "out"]
    info = {"diff": None, "note": "", "sets": 0, "full": 0, "ticks": [], "values": 0, "empty": 0, "errors": 0,
            "left_same": True, "stops": []}
    with tempfile.TemporaryDirectory(prefix="viaproc-neteval-") as tmp:
        fa, fb = Path(tmp) / "a.ir", Path(tmp) / "b.ir"
        fa.write_text(flat_text(a_text))
        fb.write_text(flat_text(b_text))
        for k in range(sets):
            queues = {c.name: [random_value(c.type, rng) for _ in range(ticks)] for c in ins}
            a, b = Side(str(fa), pkg, queues, ticks), Side(str(fb), pkg, queues, ticks)
            if a.kind or b.kind:
                info["stops"].append([k, a.done, a.kind, b.done, b.kind])
                info["note"] = info["note"] or f"第 {k} 组输入停下: {(a.err or b.err)[:160]}"
            if "error" in (a.kind, b.kind):
                info["errors"] += 1
                continue
            for x, y, who in ((a, b, "A"), (b, a, "B")):
                if x.kind == "deadlock" and y.done > x.done:
                    info.update(diff=True, note=f"第 {k} 组输入，{who} 在第 {x.done + 1} 次激活死锁，另一边没有")
                    return info
            n = min(a.done, b.done)
            if not n:
                info["empty"] += 1
                continue
            oa, ob = a.at(n), b.at(n)
            info["sets"] += 1
            info["full"] += n == ticks
            info["ticks"].append(n)
            info["diff"] = False
            for ch in outs:
                va, vb = oa.get(ch, []), ob.get(ch, [])
                info["values"] += len(va)
                if va != vb:
                    info.update(diff=True, note=f"第 {k} 组输入，输出通道 {ch} 不一样")
                    return info
            left = (set(oa) | set(ob)) - set(outs)
            info["left_same"] &= all(oa.get(ch, []) == ob.get(ch, []) for ch in left)
    return info


def official(a_text: str, b_text: str, pkg, ticks: int, sets: int, seed: int) -> dict:
    """先照原样比；有哪组是断言停下的，两边都去掉断言再完整比一遍（ignore 模式的结论本来就不管断言）。
    任何一遍跑出不同就是不同。"""
    rec = {"official_run": official_run(a_text, b_text, pkg, ticks, sets, seed)}
    if any("assert" in (s[2], s[4]) for s in rec["official_run"]["stops"]):
        rec["official_noassert"] = official_run(drop_asserts(a_text), drop_asserts(b_text), pkg, ticks, sets, seed)
    ds = [r["diff"] for r in rec.values()]
    rec["official_diff"] = True if True in ds else False if False in ds else None
    return rec


_NODE = re.compile(r"^\s*(?:ret )?([\w.]+): [^=]*= (\w+)\((.*)\)\s*$")
EFFECTS = ("send", "receive", "next_value", "assert", "trace", "cover")


def reach(before: str, after: str) -> list:
    """改动的那个节点（或那个状态初值）的值，在改动后的 proc 里顺着操作数能到哪些有外部作用的操作。

    到得了 next_value 的，接着从它写的那个状态往下走。没有 send、receive 的，改动不可能影响收发。
    按文字找操作数，宁可多到、不会少到。改动不在 proc 里的返回 ["?"]。
    """
    la, lb = before.splitlines(), after.splitlines()
    at = [i for i, (x, y) in enumerate(zip(la, lb)) if x != y]
    if len(la) != len(lb) or len(at) != 1:
        return ["?"]
    i = at[0]
    s = max((k for k in range(i + 1) if re.match(r"(top )?(proc|fn) ", lb[k])), default=-1)
    if s < 0 or lb[s].startswith(("fn ", "top fn ")):
        return ["?"]
    e = next(k for k in range(s, len(lb)) if lb[k].startswith("}"))
    nodes = {}
    for line in lb[s + 1:e]:
        m = _NODE.match(line)
        if m:
            args = _STR.sub("", m.group(3))
            nodes[m.group(1)] = (m.group(2), set(re.findall(r"[A-Za-z_][\w.]*", args)), args)

    def state_of(args):
        m = re.search(r"state_element=(\w+)", args)
        return m.group(1) if m else None

    if i == s:                                   # 状态初值：看是第几个状态变了
        pkg = net.parse(after)
        name = re.match(r"(?:top )?proc (\w+)", lb[s]).group(1)
        ea = net.parse(before).procs[name]
        states = changed_states(ea.lines[0], pkg.procs[name].lines[0])
        if states is None:
            return ["?"]
        hit = {n for n, (op, _, args) in nodes.items() if op == "state_read" and state_of(args) in states}
    else:
        m = _NODE.match(lb[i])
        if not m:
            return ["?"]
        hit = {m.group(1)}
    while True:
        written = {state_of(a) for n in hit for op, _, a in [nodes[n]] if op in ("state_read", "next_value")}
        for n in hit:                            # next_value(param=读状态的节点, value=...)
            op, uses, _ = nodes[n]
            if op == "next_value":
                written |= {state_of(nodes[u][2]) for u in uses if u in nodes and nodes[u][0] == "state_read"}
        more = {n for n, (op, uses, args) in nodes.items()
                if n not in hit and (uses & hit or (op == "state_read" and state_of(args) in written - {None}))}
        if not more:
            break
        hit |= more
    return sorted({nodes[n][0] for n in hit} & set(EFFECTS))


def changed_states(head_a: str, head_b: str):
    """两行 proc 头只差一个状态初值时，返回那个状态的名字（集合）；认不出返回 None。"""
    def split(text):
        out, depth, cur = [], 0, ""
        for ch in text:
            depth += ch in "([{<"
            depth -= ch in ")]}>"
            if ch == "," and depth == 0:
                out.append(cur.strip())
                cur = ""
            else:
                cur += ch
        return out + [cur.strip()]

    def parse(head):
        body = head[head.index(">(") + 2 if ">(" in head else head.index("(") + 1:head.rindex(")")]
        parts = split(body)
        init = next(p for p in parts if p.startswith("init="))
        names = [p.split(":", 1)[0] for p in parts if ":" in p and not p.startswith(("init=", "non_synth="))]
        return names, split(init[len("init={"):-1])

    na, ia = parse(head_a)
    nb, ib = parse(head_b)
    if na != nb or len(ia) != len(na) or len(ib) != len(nb):
        return None
    return {n for n, x, y in zip(na, ia, ib) if x != y} or None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("net_results")
    ap.add_argument("out")
    ap.add_argument("--per-pair", type=int, default=5)
    ap.add_argument("--ticks", type=int, default=64)
    ap.add_argument("--sets", type=int, default=4)
    ap.add_argument("--sets-eq", type=int, default=20)
    ap.add_argument("--recheck", default="", help="旧输出：结论沿用，只重做官方解释器那一步")
    ap.add_argument("--originals", action="store_true")
    ap.add_argument("--strict-eq", action="store_true", help="判等价的负例再用 strict 模式（连断言一起比）判一次")
    ap.add_argument("--only", default="", help="只跑 tag 里含这些字样的，逗号分隔")
    ap.add_argument("--seed", type=int, default=20261224)
    ap.add_argument("--budget", type=float, default=300.0)
    a = ap.parse_args()
    tags = []
    for f in sorted(Path(a.net_results).glob("pairs*.jsonl")):
        for line in f.read_text().splitlines():
            r = json.loads(line)
            if r.get("verdict") == "EQUIVALENT" and r.get("network"):
                tags.append(r["tag"])
    out = Path(a.out)
    done = set()
    if out.exists():
        for line in out.read_text().splitlines():
            r = json.loads(line)
            done.add((r["tag"], r["mutant"]))
    old = {}
    if a.recheck:
        for line in Path(a.recheck).read_text().splitlines():
            r = json.loads(line)
            old[(r["tag"], r["mutant"])] = r
    xls_dir = Path(os.environ.get("XLS_DIR", "xls"))
    with out.open("a") as log:
        for tag in sorted(set(tags)):
            if a.only and not any(o in tag for o in a.only.split(",")):
                continue
            d = Path(a.corpus) / tag
            raw, text = d / "raw.ir", (d / "opt.ir").read_text()
            pkg = top_pkg(text)
            if a.originals:
                if (tag, None) in done:
                    continue
                rec = {"tag": tag, "mutant": None, "verdict": "EQUIVALENT"}
                rec.update(official(raw.read_text(), text, pkg, a.ticks, a.sets_eq, a.seed))
                log.write(json.dumps(rec, ensure_ascii=False) + "\n")
                log.flush()
                run = rec["official_run"]
                print(f"{tag[:60]:60s} 官方跑出不同: {rec['official_diff']}  组数 {run['sets']} 输出值 {run['values']}"
                      + (f"；去掉断言 {rec['official_noassert']['sets']} 组 {rec['official_noassert']['values']} 个值"
                         if "official_noassert" in rec else ""), flush=True)
                continue
            for k, mu in enumerate(mutate.mutants(text, a.per_pair, a.seed)):
                if (tag, k) in done:
                    continue
                rec = {"tag": tag, "mutant": k, "kind": mu.kind, "desc": mu.desc}
                with tempfile.TemporaryDirectory(prefix="viaproc-netmut-") as tmp:
                    mp = Path(tmp) / "mutant.ir"
                    mp.write_text(mu.text)
                    if a.recheck:
                        was = old[(tag, k)]
                        assert was["desc"] == mu.desc, f"{tag} m{k}: 不是同一个负例"
                        rec.update({x: was[x] for x in ("verdict", "reason", "total_s") if x in was})
                    rc = 0 if a.recheck else xls._run([str(xls_dir / "opt_main"), str(mp)], 300)[0]
                    if rc != 0:
                        rec["verdict"] = "INVALID_MUTANT"
                    elif not a.recheck:
                        res = analyze(str(raw), str(mp), Options(prove_budget=a.budget, official_replay=False))
                        rec["verdict"] = res["verdict"]
                        rec["reason"] = (res.get("reason") or "")[:300]
                        rec["total_s"] = res["times"].get("total")
                    if rec["verdict"] != "INVALID_MUTANT":
                        sets = a.sets_eq if rec["verdict"] == "EQUIVALENT" else a.sets
                        rec["reach"] = reach(text, mu.text)
                        rec.update(official(raw.read_text(), mu.text, pkg, a.ticks, sets, a.seed ^ k))
                    if rec["verdict"] == "EQUIVALENT" and a.strict_eq:
                        res = analyze(str(raw), str(mp), Options(mode="strict", prove_budget=a.budget,
                                                                 official_replay=False))
                        rec["strict_verdict"] = res["verdict"]
                        rec["strict_reason"] = (res.get("reason") or "")[:300]
                log.write(json.dumps(rec, ensure_ascii=False) + "\n")
                log.flush()
                print(f"{rec['verdict']:14s} {tag[:50]:50s} m{k:02d} 官方跑出不同: {rec.get('official_diff')}  "
                      f"{mu.desc[:50]}", flush=True)


if __name__ == "__main__":
    main()
