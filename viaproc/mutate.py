"""造负例：在 IR 文本上做小改动（改常数、换运算、对调操作数、改初值）。

只做"改完类型仍然对得上"的改动；改完是否真是合法 IR，由调用方再用解析器和官方工具确认。
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import List, Optional

OP_SWAP = {
    "add": "sub", "sub": "add",
    "and": "or", "or": "and", "xor": "or", "nand": "and", "nor": "or",
    "eq": "ne", "ne": "eq",
    "ult": "ule", "ule": "ult", "ugt": "uge", "uge": "ugt",
    "slt": "sle", "sle": "slt", "sgt": "sge", "sge": "sgt",
    "shll": "shrl", "shrl": "shll", "shra": "shrl",
    "zero_ext": "sign_ext", "sign_ext": "zero_ext",
    "and_reduce": "or_reduce", "or_reduce": "and_reduce",
    "umul": "smul", "smul": "umul",
}
SWAPPABLE = {"sub", "ult", "ule", "ugt", "uge", "slt", "sle", "sgt", "sge"}

NODE_RE = re.compile(r"^(\s*(?:ret\s+)?[\w.]+:\s*)(.+?)(\s=\s)(\w+)\((.*)\)\s*$")


@dataclass
class Mutant:
    kind: str       # lit | op | swap | cases | init
    line_no: int    # 从 0 数
    desc: str
    text: str


def _split_top(s: str) -> List[str]:
    out, depth, cur, in_str = [], 0, [], False
    for ch in s:
        if in_str:
            cur.append(ch)
            if ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            cur.append(ch)
        elif ch in "([{":
            depth += 1
            cur.append(ch)
        elif ch in ")]}":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur:
        out.append("".join(cur))
    return out


def _sites(lines: List[str]):
    """列出所有可以下手的位置：(种类, 行号, 附加信息)。"""
    sites = []
    for i, line in enumerate(lines):
        st = line.strip()
        m = re.match(r"^(?:top\s+)?proc\s.*init=\{(.*?)\}", st)
        if m:
            vals = _split_top(m.group(1))
            for j, v in enumerate(vals):
                if re.fullmatch(r"\s*\d+\s*", v):
                    sites.append(("init", i, j))
            continue
        m = NODE_RE.match(line)
        if not m:
            continue
        typ, op, args = m.group(2).strip(), m.group(4), m.group(5)
        if op == "literal":
            mt = re.fullmatch(r"bits\[(\d+)\]", typ)
            mv = re.search(r"\bvalue=(\d+)\b", args)
            if mt and mv and int(mt.group(1)) > 0:
                sites.append(("lit", i, int(mt.group(1))))
        if op in OP_SWAP:
            sites.append(("op", i, OP_SWAP[op]))
        if op in SWAPPABLE:
            sites.append(("swap", i, None))
        if op in ("sel", "priority_sel", "one_hot_sel"):
            mc = re.search(r"cases=\[([^\]]*)\]", args)
            if mc and len(_split_top(mc.group(1))) >= 2:
                sites.append(("cases", i, None))
    return sites


def _apply(lines: List[str], site, rng: random.Random) -> Optional[Mutant]:
    kind, i, extra = site
    line = lines[i]
    new = None
    desc = ""
    if kind == "init":
        m = re.search(r"init=\{(.*?)\}", line)
        vals = _split_top(m.group(1))
        old = int(vals[extra])
        nv = old ^ 1
        vals[extra] = (" " if vals[extra].startswith(" ") else "") + str(nv)
        new = line[:m.start(1)] + ",".join(vals) + line[m.end(1):]
        desc = f"第 {extra} 个状态初值 {old} -> {nv}"
    else:
        m = NODE_RE.match(line)
        head, typ, eq, op, args = m.groups()
        name = head.strip().rstrip(":")
        if kind == "lit":
            mv = re.search(r"\bvalue=(\d+)\b", args)
            old = int(mv.group(1))
            nv = old ^ (1 << rng.randrange(extra))
            args2 = args[:mv.start(1)] + str(nv) + args[mv.end(1):]
            new = f"{head}{typ}{eq}{op}({args2})"
            desc = f"{name}: 常数 {old} -> {nv}"
        elif kind == "op":
            new = f"{head}{typ}{eq}{extra}({args})"
            desc = f"{name}: {op} -> {extra}"
        elif kind == "swap":
            parts = _split_top(args)
            if len(parts) < 2:
                return None
            a, b = parts[0], parts[1]
            if a.strip() == b.strip():
                return None
            parts[0], parts[1] = b.strip(), " " + a.strip()
            new = f"{head}{typ}{eq}{op}({','.join(parts)})"
            desc = f"{name}: {op} 的两个操作数对调"
        elif kind == "cases":
            mc = re.search(r"cases=\[([^\]]*)\]", args)
            cs = [c.strip() for c in _split_top(mc.group(1))]
            j = rng.randrange(len(cs) - 1)
            if cs[j] == cs[j + 1]:
                return None
            cs[j], cs[j + 1] = cs[j + 1], cs[j]
            args2 = args[:mc.start(1)] + ", ".join(cs) + args[mc.end(1):]
            new = f"{head}{typ}{eq}{op}({args2})"
            desc = f"{name}: {op} 的第 {j}、{j + 1} 个分支对调"
    if new is None or new == line:
        return None
    out = list(lines)
    out[i] = new
    return Mutant(kind=kind, line_no=i, desc=desc, text="\n".join(out) + "\n")


def mutants(text: str, n: int, seed: int) -> List[Mutant]:
    """从一份 IR 文本造最多 n 个改坏的版本（各改一处）。"""
    rng = random.Random(seed)
    lines = text.splitlines()
    sites = _sites(lines)
    rng.shuffle(sites)
    # 各种类轮流取，避免全是"换运算"
    by_kind = {}
    for s in sites:
        by_kind.setdefault(s[0], []).append(s)
    order = []
    while any(by_kind.values()):
        for k in ("lit", "op", "swap", "cases", "init"):
            if by_kind.get(k):
                order.append(by_kind[k].pop())
    out = []
    for s in order:
        if len(out) >= n:
            break
        mu = _apply(lines, s, rng)
        if mu is not None:
            out.append(mu)
    return out
