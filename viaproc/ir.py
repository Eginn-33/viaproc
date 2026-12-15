"""XLS IR 文本解析器（独立实现，不依赖任何 XLS 代码）。

只支持：一个包里若干 fn 加一个新式 proc（通道写在 proc 头的尖括号里）。
遇到不认识的结构一律抛 Unsupported，不猜。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


class Unsupported(Exception):
    """范围外的 IR 结构。"""


class ParseError(Exception):
    pass


# ---------------------------------------------------------------- 类型
# ('bits', w) | ('tuple', [t...]) | ('array', elem, n) | ('token',)
Type = tuple


def split_top(s: str, sep: str = ",") -> List[str]:
    """按顶层分隔符切分，尊重 () [] {} <> 和双引号。"""
    out, depth, cur, in_str, esc = [], 0, [], False, False
    for ch in s:
        if in_str:
            cur.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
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
        elif ch == sep and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        out.append(tail)
    return out


def parse_type(s: str) -> Type:
    s = s.strip()
    # 数组后缀：最右边的 [N] 是最外层
    dims = []
    while True:
        m = re.match(r"^(.*)\[(\d+)\]$", s, re.S)
        if not m:
            break
        head = m.group(1).strip()
        if head == "bits":
            base: Type = ("bits", int(m.group(2)))
            s = ""
            break
        dims.append(int(m.group(2)))
        s = head
    else:
        base = None  # pragma: no cover
    if s == "":
        pass
    elif s == "token":
        base = ("token",)
    elif s.startswith("(") and s.endswith(")"):
        inner = s[1:-1].strip()
        base = ("tuple", [parse_type(x) for x in split_top(inner)] if inner else [])
    else:
        raise ParseError(f"看不懂的类型: {s!r}")
    # dims 是从外到内收集的；最先剥下来的是最外层
    for n in reversed(dims):
        base = ("array", base, n)
    return base


def type_str(t: Type) -> str:
    k = t[0]
    if k == "bits":
        return f"bits[{t[1]}]"
    if k == "token":
        return "token"
    if k == "tuple":
        return "(" + ", ".join(type_str(x) for x in t[1]) + ")"
    return f"{type_str(t[1])}[{t[2]}]"


def flat_width(t: Type) -> int:
    k = t[0]
    if k == "bits":
        return t[1]
    if k == "token":
        return 0
    if k == "tuple":
        return sum(flat_width(x) for x in t[1])
    return flat_width(t[1]) * t[2]


# ---------------------------------------------------------------- 字面值
def _parse_int(tok: str) -> int:
    tok = tok.strip().replace("_", "")
    if ":" in tok:  # 形如 bits[8]:5
        tok = tok.rsplit(":", 1)[1].strip()
    neg = tok.startswith("-")
    if neg:
        tok = tok[1:]
    v = int(tok, 0)
    return -v if neg else v


def parse_value(s: str, t: Type) -> Any:
    """按类型解析字面值。bits -> int；tuple/array -> list；token -> None。"""
    s = s.strip()
    k = t[0]
    if k == "token":
        return None
    if k == "bits":
        v = _parse_int(s)
        return v & ((1 << t[1]) - 1) if t[1] else 0
    if k == "tuple":
        if not (s.startswith("(") and s.endswith(")")):
            raise ParseError(f"元组字面值格式不对: {s!r}")
        inner = s[1:-1].strip()
        parts = split_top(inner) if inner else []
        if len(parts) != len(t[1]):
            raise ParseError(f"元组元素个数不对: {s!r} vs {type_str(t)}")
        return [parse_value(p, tt) for p, tt in zip(parts, t[1])]
    if not (s.startswith("[") and s.endswith("]")):
        raise ParseError(f"数组字面值格式不对: {s!r}")
    parts = split_top(s[1:-1].strip())
    if len(parts) != t[2]:
        raise ParseError(f"数组元素个数不对: {s!r} vs {type_str(t)}")
    return [parse_value(p, t[1]) for p in parts]


# ---------------------------------------------------------------- 结构
@dataclass
class Node:
    name: str
    type: Type
    op: str
    operands: List[str]
    attrs: Dict[str, str]
    is_ret: bool = False


@dataclass
class Fn:
    name: str
    params: List[Tuple[str, Type]]
    ret_type: Type
    nodes: Dict[str, Node] = field(default_factory=dict)
    order: List[str] = field(default_factory=list)
    ret: Optional[str] = None


@dataclass
class Channel:
    name: str
    type: Type
    direction: str  # 'in' | 'out'


@dataclass
class StateElem:
    name: str
    type: Type
    init: Any


@dataclass
class Proc:
    name: str
    channels: Dict[str, Channel]
    state: List[StateElem]
    nodes: Dict[str, Node] = field(default_factory=dict)
    order: List[str] = field(default_factory=list)
    non_synth: List[str] = field(default_factory=list)


@dataclass
class Package:
    name: str
    fns: Dict[str, Fn]
    proc: Proc
    sha256: str


NODE_RE = re.compile(r"^(ret\s+)?([\w.]+):\s*(.+?)\s=\s(\w+)\((.*)\)\s*$", re.S)

# 这些关键字参数的值是节点引用（其余都是属性）
REF_SCALAR = {"predicate", "default"}
REF_LIST = {"cases", "indices", "invariant_args", "data_operands"}


def _parse_node(line: str) -> Node:
    m = NODE_RE.match(line.strip())
    if not m:
        raise ParseError(f"看不懂的节点行: {line.strip()[:120]!r}")
    is_ret, name, typ, op, args = m.groups()
    operands: List[str] = []
    attrs: Dict[str, str] = {}
    for part in split_top(args):
        mm = re.match(r"^(\w+)=(.*)$", part, re.S)
        if mm and not part.startswith('"'):
            attrs[mm.group(1)] = mm.group(2).strip()
        else:
            operands.append(part)
    return Node(name=name, type=parse_type(typ), op=op, operands=operands,
                attrs=attrs, is_ret=bool(is_ret))


def node_refs(n: Node) -> List[str]:
    """一个节点依赖的所有节点名。"""
    refs = list(n.operands)
    for k in REF_SCALAR:
        if k in n.attrs:
            refs.append(n.attrs[k])
    for k in REF_LIST:
        if k in n.attrs:
            inner = n.attrs[k].strip()
            if inner.startswith("[") and inner.endswith("]"):
                refs += [x for x in split_top(inner[1:-1]) if x]
    if n.op == "next_value" and "value" in n.attrs:
        refs.append(n.attrs["value"])
    return refs


_ATTR_LIST_CACHE: Dict[Tuple[int, str], Tuple[Any, List[str]]] = {}


def attr_list(n: Node, key: str) -> List[str]:
    """结果按节点缓存（同时存着节点本身，免得节点被回收后编号被别的对象占用）。调用方不要改返回的列表。"""
    hit = _ATTR_LIST_CACHE.get((id(n), key))
    if hit is not None and hit[0] is n:
        return hit[1]
    inner = n.attrs.get(key, "[]").strip()
    if not (inner.startswith("[") and inner.endswith("]")):
        raise ParseError(f"{n.name}: {key} 不是列表")
    out = [x for x in split_top(inner[1:-1]) if x]
    _ATTR_LIST_CACHE[(id(n), key)] = (n, out)
    return out


def _strip_pos(s: str) -> str:
    return re.sub(r"\s+pos=\[[^\]]*\]", "", s).strip()


def _parse_proc_header(line: str) -> Proc:
    m = re.match(r"^(?:top\s+)?proc\s+(\w+)\s*<(.*?)>\s*\((.*)\)\s*\{\s*$", line.strip(), re.S)
    if not m:
        if re.match(r"^(?:top\s+)?proc\s+\w+\s*\(", line.strip()):
            raise Unsupported("旧式 proc（全局通道）")
        raise ParseError(f"看不懂的 proc 头: {line.strip()[:160]!r}")
    name, chans_s, params_s = m.groups()
    channels: Dict[str, Channel] = {}
    for part in split_top(chans_s):
        mm = re.match(r"^(\w+):\s*(.+)\s+(in|out)(?:\s+.*)?$", part.strip(), re.S)
        if not mm:
            raise ParseError(f"看不懂的通道声明: {part!r}")
        channels[mm.group(1)] = Channel(mm.group(1), parse_type(mm.group(2)), mm.group(3))
    state: List[StateElem] = []
    init_vals: List[str] = []
    decls: List[Tuple[str, Type]] = []
    non_synth: List[str] = []
    for part in split_top(params_s):
        if part.startswith("init="):
            inner = part[len("init="):].strip()
            if not (inner.startswith("{") and inner.endswith("}")):
                raise ParseError(f"看不懂的 init: {part!r}")
            init_vals = split_top(inner[1:-1])
        elif part.startswith("non_synth="):
            # 优化器给"只服务于断言/打印"的状态元素做的标记。这些元素本身照常
            # 声明在前面，语义上就是普通状态；这里只把名单记下来。
            inner = part[len("non_synth="):].strip()
            if not (inner.startswith("{") and inner.endswith("}")):
                raise ParseError(f"看不懂的 non_synth: {part!r}")
            non_synth = split_top(inner[1:-1])
        else:
            p = _strip_pos(part)
            mm = re.match(r"^(\w+):\s*(.+)$", p, re.S)
            if not mm:
                raise ParseError(f"看不懂的状态声明: {part!r}")
            decls.append((mm.group(1), parse_type(mm.group(2))))
    if len(init_vals) != len(decls):
        raise ParseError(f"状态个数 {len(decls)} 和初值个数 {len(init_vals)} 对不上")
    for (n, t), v in zip(decls, init_vals):
        state.append(StateElem(n, t, parse_value(v, t)))
    names = {n for n, _ in decls}
    for n in non_synth:
        if n not in names:
            raise ParseError(f"non_synth 里的 {n} 不是已声明的状态元素")
    return Proc(name=name, channels=channels, state=state, non_synth=non_synth)


def _parse_fn_header(line: str) -> Fn:
    m = re.match(r"^(?:top\s+)?fn\s+(\w+)\s*\((.*)\)\s*->\s*(.+?)\s*\{\s*$", line.strip(), re.S)
    if not m:
        raise ParseError(f"看不懂的 fn 头: {line.strip()[:160]!r}")
    name, params_s, ret_s = m.groups()
    params = []
    for part in split_top(params_s):
        p = re.sub(r"\s+id=\d+", "", _strip_pos(part)).strip()
        mm = re.match(r"^(\w+):\s*(.+)$", p, re.S)
        if not mm:
            raise ParseError(f"看不懂的参数: {part!r}")
        params.append((mm.group(1), parse_type(mm.group(2))))
    return Fn(name=name, params=params, ret_type=parse_type(ret_s))


def parse_package(text: str) -> Package:
    sha = hashlib.sha256(text.encode()).hexdigest()
    pkg_name = None
    fns: Dict[str, Fn] = {}
    procs: List[Proc] = []
    cur: Any = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("//"):
            continue
        if cur is None:
            if line.startswith("package "):
                pkg_name = line.split()[1]
            elif line.startswith("file_number "):
                continue
            elif re.match(r"^(top\s+)?fn\s", line):
                cur = _parse_fn_header(line)
            elif re.match(r"^(top\s+)?proc\s", line):
                cur = _parse_proc_header(line)
            elif line.startswith("chan "):
                raise Unsupported("全局通道声明")
            elif re.match(r"^(top\s+)?block\s", line):
                raise Unsupported("block")
            else:
                raise ParseError(f"顶层看不懂: {line[:120]!r}")
            continue
        if line == "}":
            if isinstance(cur, Fn):
                fns[cur.name] = cur
            else:
                procs.append(cur)
            cur = None
            continue
        if line.startswith("chan_interface "):
            continue
        if line.startswith("chan ") or line.startswith("proc_instantiation "):
            raise Unsupported("proc 内部声明通道或实例化子 proc")
        if line.startswith("#"):
            continue
        n = _parse_node(line)
        if n.name in cur.nodes:
            raise ParseError(f"节点重名: {n.name}")
        cur.nodes[n.name] = n
        cur.order.append(n.name)
        if n.is_ret and isinstance(cur, Fn):
            cur.ret = n.name
    if cur is not None:
        raise ParseError("文件在定义中间结束")
    if len(procs) != 1:
        raise Unsupported(f"包里有 {len(procs)} 个 proc，目前只支持 1 个")
    for f in fns.values():
        if f.ret is None:
            raise ParseError(f"fn {f.name} 没有 ret")
    return Package(name=pkg_name or "", fns=fns, proc=procs[0], sha256=sha)


def topo_order(nodes: Dict[str, Node], order: List[str], externals=()) -> List[str]:
    """按依赖排序（迭代实现，避免递归过深）。externals: 不是节点但可引用的名字（函数参数）。"""
    done: Dict[str, bool] = {e: True for e in externals if e not in nodes}
    out: List[str] = []
    for root in order:
        if root in done:
            continue
        stack = [(root, iter(node_refs(nodes[root])))]
        done[root] = False
        while stack:
            name, it = stack[-1]
            advanced = False
            for r in it:
                if r in done and r not in nodes:
                    continue
                if r not in nodes:
                    raise ParseError(f"{name} 引用了不存在的节点 {r}")
                if r not in done:
                    done[r] = False
                    stack.append((r, iter(node_refs(nodes[r]))))
                    advanced = True
                    break
                if done[r] is False and r != name:
                    # 正在访问中：有环
                    if any(s[0] == r for s in stack):
                        raise ParseError(f"节点依赖成环: {r}")
            if not advanced:
                done[name] = True
                out.append(name)
                stack.pop()
    return out
