"""多 proc 的包：把 proc 网络展开、两边对齐、拆成一对对单 proc，再按"逐个实例都等价"下结论。

这个文件属于需要信任的部分（复查网络证书时用它），只依赖 ir.py。

## 网络是什么

一个包从 top proc 开始：proc 可以用 `chan` 声明内部通道，用 `proc_instantiation` 实例化别的 proc
并把通道接给它。从 top 往下展开，每个实例有一条路径（从 top 起一串实例名，top 自己是空路径），
每条通道有一个全局名字：top 的接口通道是 ("ext", 名字)，路径 p 上的实例声明的内部通道是
("int", p, 名字)。实例的每个接口通道都接到某条全局通道上。

## 两边对齐要满足什么（align）

- 实例路径相同，而且次序相同（每个 proc 里 proc_instantiation 行的先后、深度优先展开）：XLS 的解释器按这个
  次序轮流跑各个实例，网络里有非阻塞接收时，先跑谁会改变它看到的"有没有数据"（bench/net/inst_order/）；
- 每个实例的接口通道接到的全局通道相同（按接口通道的位置一一对应）；
- 每条内部通道的声明除了编号 `id=` 以外逐字相同（类型、种类、深度、流控这些都一样）；
- top 的接口通道相同。

## 拆成单 proc（extract）

对一个实例所用的 proc，单独写成一个只有它一个 proc 的包（带上包里全部函数，标成 top）。
它自己声明的内部通道：它自己发的那一端照原名当成输出通道，它自己收的那一端改名成
`<名字>__viaproc_r` 当成输入通道（同一个 proc 两端都用就是"自己接自己"）。
`chan`、`proc_instantiation` 两种行去掉。别的一律不动。

## 两边的通道操作先后要一样（channel_order）

XLS 的一次激活不是一下子做完的：它按 token 和数据依赖的先后一个个做通道操作，遇到没数据的阻塞接收
（或者满了的 FIFO 上的发送）就停在那里，前面已经做了的发送、接收都已经生效。所以光是"每次激活发了什么、
收没收"相同还不够：一边先发请求再等回复，另一边先等回复再发请求，一个能跑、一个会死锁。

因此对每一对拆出来的 proc 还要求：把通道操作（send / receive 节点）按"通道名 + 收或发"标记，
算出"操作 u 的结果（经 token 或数据，任意多步）被操作 v 用到"这个先后关系，两边按标记必须完全相同；
同一个标记有几个操作节点时（谓词互斥的几个发送之类），要求先后关系只看标记（同一标记的节点对别的
标记的先后一样），否则不认。

并且每一边自己的先后关系必须把所有标记排成一条线（任意两个不同标记都有先后）。原因：两个没有先后的通道
操作，XLS 做的次序不是"任选"，而是由整个节点图（包括跟通道无关的节点）定的，两边可能定得不一样——
一边因为某个接收的结果被下游用到就先收、另一边先发，网络一个死锁一个不死锁；XLS 自己的优化器删掉一个
没用的节点就能改变这一点（bench/net/unordered/ 是这样一对）。排成一条线以后，不管实现怎么选，
一次激活里通道操作的次序只有一种，两边一样。代价：一次激活里有互相独立的通道操作的 proc 判不了。

## 结论为什么成立

XLS 运行一个网络：每个实例一次次激活，一次激活里一个个做通道操作，次序一定符合上面的先后关系
（token 和数据依赖），而先后关系把它们排成了一条线，所以次序就是这一条；阻塞接收没数据、发送的 FIFO
满了（如果会满）就停在那一步，等条件满足再接着做；非阻塞接收在它
被做的那一刻看 FIFO 空不空；激活做完才开始下一次。

单 proc 证书说的是：对任意一串每次激活的输入（每个接收通道一个任意值和任意的"有没有数据"），两边每次
激活里每个接收通道收没收、每个发送通道发没发、发了什么都相同（obs_recv 必须为真）。一个操作做不做、发什么，
只能依赖先后关系里排在它前面的操作收到的数据（依赖本身就是先后关系），所以"两边对任意输入都相同"
推出：给定前面那些操作收到的数据，这个操作两边做不做、发什么也相同。

对执行的步数归纳，让 B 的网络一步步照着 A 的走：每一步是某个实例做它这次激活里的下一个通道操作。
两边的通道操作都排成同一条线，所以 A 这个实例下一个要做的操作在 B 也是下一个；这个操作两边做不做、收到或发出什么相同，
它停不停（FIFO 空、满）只看 FIFO 状态，两边也相同。于是每一步之后所有 FIFO 内容相同、每个实例做到同一个
位置、每个实例都处在自己那份证书的不变量里；反过来 B 的每一步 A 也能照着走。两边网络对外每个通道的
行为（包括会不会停住、停在哪）完全相同。这里要求两边挑哪个实例接着跑也一样：XLS 的解释器按实例化的次序
轮流跑各个实例，两边实例化次序相同（对齐时核对过）、每个实例的进度相同，所以挑的是同一个。网络里只有阻塞接收时，
结果本来就和调度无关；这个要求是为非阻塞接收准备的。这个论证不依赖发送会不会因 FIFO 满而停。

前提：每个实例的证书 conflict_free 为真（一次激活里同一通道最多做一次）；断言按证书的 mode 处理；
激活与激活之间的边界（state 在激活做完时更新）两边相同，这是 XLS 的规定。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import ir

RECV_SUFFIX = "__viaproc_r"
NET_FORMAT = "viaproc-net/1"
MAX_DEPTH = 64

HEAD_RE = re.compile(r"^(top\s+)?(fn|proc)\s+(\w+)")
CHAN_RE = re.compile(r"^chan\s+(\w+)\((.*)\)\s*$")
IFACE_RE = re.compile(r"^chan_interface\s+(\w+)\((.*)\)\s*$")
INST_RE = re.compile(r"^proc_instantiation\s+(\w+)\((.*)\)\s*$")
PROC_HEAD_RE = re.compile(r"^(?:top\s+)?proc\s+(\w+)\s*<(.*?)>\s*\((.*)\)\s*\{\s*$", re.S)


class NetError(Exception):
    """网络结构不在支持范围内，或两边对不上。"""


@dataclass
class ProcBlock:
    name: str
    is_top: bool
    lines: List[str]                                   # 整个 proc 的原文（含头和收尾的 "}"）
    iface: List[Tuple[str, str, str]] = field(default_factory=list)   # 接口通道 (名字, 类型文本, in/out)，按头里的次序
    chans: Dict[str, str] = field(default_factory=dict)              # 内部通道名 -> 声明里去掉 id= 的部分
    chan_types: Dict[str, str] = field(default_factory=dict)
    insts: List[Tuple[str, List[str], str]] = field(default_factory=list)   # (实例名, 接上的通道, proc 名)


@dataclass
class Pkg:
    header: List[str]
    fns: List[List[str]]
    procs: Dict[str, ProcBlock]
    top: str
    sha256: str


def _split_args(s: str) -> List[str]:
    return [x.strip() for x in ir.split_top(s) if x.strip()]


def parse(text: str) -> Pkg:
    sha = hashlib.sha256(text.encode()).hexdigest()
    header: List[str] = []
    fns: List[List[str]] = []
    procs: Dict[str, ProcBlock] = {}
    cur: Optional[List[str]] = None
    kind = name = None
    top = None
    for line in text.splitlines():
        if cur is None:
            m = HEAD_RE.match(line)
            if m:
                cur, kind, name = [line], m.group(2), m.group(3)
                if m.group(1):
                    if top is not None:
                        raise NetError("包里有不止一个 top")
                    top = name
            elif line.strip():
                if re.match(r"^\s*chan\s", line):
                    raise NetError("全局通道声明（旧式 proc）不在支持范围内")
                header.append(line)
            continue
        cur.append(line)
        if line == "}":
            if kind == "fn":
                fns.append(cur)
            else:
                if name in procs:
                    raise NetError(f"proc 重名: {name}")
                procs[name] = _proc_block(name, name == top, cur)
            cur = None
    if cur is not None:
        raise NetError("文件在定义中间结束")
    if top is None or top not in procs:
        raise NetError("没有 top proc")
    return Pkg(header=header, fns=fns, procs=procs, top=top, sha256=sha)


def _proc_block(name: str, is_top: bool, lines: List[str]) -> ProcBlock:
    m = PROC_HEAD_RE.match(lines[0].strip())
    if not m:
        raise NetError(f"看不懂的 proc 头: {lines[0][:160]!r}")
    pb = ProcBlock(name=name, is_top=is_top, lines=lines)
    for part in _split_args(m.group(2)):
        mm = re.match(r"^(\w+):\s*(.+)\s+(in|out)(?:\s+.*)?$", part, re.S)
        if not mm:
            raise NetError(f"看不懂的通道声明: {part!r}")
        pb.iface.append((mm.group(1), mm.group(2).strip(), mm.group(3)))
    for raw in lines[1:-1]:
        line = raw.strip()
        mc = CHAN_RE.match(line)
        if mc:
            cname, body = mc.group(1), mc.group(2)
            parts = _split_args(body)
            if not parts:
                raise NetError(f"看不懂的通道声明: {line[:160]!r}")
            pb.chan_types[cname] = parts[0]
            pb.chans[cname] = ", ".join(p for p in parts if not p.startswith("id="))
            continue
        mi = INST_RE.match(line)
        if mi:
            args = _split_args(mi.group(2))
            procs = [a for a in args if a.startswith("proc=")]
            if len(procs) != 1:
                raise NetError(f"看不懂的实例化: {line[:160]!r}")
            pb.insts.append((mi.group(1), [a for a in args if not a.startswith("proc=")], procs[0][5:]))
    return pb


# ---------------------------------------------------------------- 展开
@dataclass
class Instance:
    path: Tuple[str, ...]
    proc: str
    binding: List[tuple]          # 接口通道次序上，每个接到的全局通道


def elaborate(pkg: Pkg) -> Tuple[List[Instance], Dict[tuple, str]]:
    """从 top 展开。返回 (实例清单（按路径排好）, {内部全局通道: 声明（去掉 id）})。"""
    insts: List[Instance] = []
    decls: Dict[tuple, str] = {}

    def rec(proc_name: str, path: Tuple[str, ...], binding: List[tuple], depth: int):
        if depth > MAX_DEPTH:
            raise NetError("实例化嵌套过深（或成环）")
        pb = pkg.procs.get(proc_name)
        if pb is None:
            raise NetError(f"实例化了不存在的 proc: {proc_name}")
        if len(binding) != len(pb.iface):
            raise NetError(f"{'/'.join(path) or 'top'}: 接上的通道个数 {len(binding)} 和 {proc_name} 的接口个数 "
                           f"{len(pb.iface)} 不一样")
        insts.append(Instance(path=path, proc=proc_name, binding=binding))
        scope: Dict[str, tuple] = {n: g for (n, _, _), g in zip(pb.iface, binding)}
        for cname, decl in pb.chans.items():
            if cname in scope:
                raise NetError(f"{proc_name}: 内部通道 {cname} 和接口通道重名")
            g = ("int", path, cname)
            scope[cname] = g
            decls[g] = decl
        seen = set()
        for iname, args, child in pb.insts:
            if iname in seen:
                raise NetError(f"{proc_name}: 实例名重复 {iname}")
            seen.add(iname)
            try:
                rec(child, path + (iname,), [scope[a] for a in args], depth + 1)
            except KeyError as e:
                raise NetError(f"{proc_name}: 实例 {iname} 接了不认识的通道 {e}")

    top = pkg.procs[pkg.top]
    rec(pkg.top, (), [("ext", n) for n, _, _ in top.iface], 0)
    # 不排序：实例的次序就是展开的次序（每个 proc 里按 proc_instantiation 行出现的先后，深度优先）。
    # XLS 的解释器按这个次序轮流跑各个实例，网络里有非阻塞接收时结果跟它有关，所以两边要逐个比次序。
    return insts, decls


def is_network(text: str) -> bool:
    """这份 IR 用不用得着网络的办法：top 声明了通道或实例化了别的 proc（单个 proc 自己接自己也算）。"""
    try:
        pkg = parse(text)
    except NetError:
        return False
    pb = pkg.procs[pkg.top]
    return bool(pb.chans or pb.insts)


# ---------------------------------------------------------------- 拆成单 proc
def extract(pkg: Pkg, proc_name: str) -> str:
    """把一个 proc 单独写成一个包（见文件开头的说明）。输出是确定的：同样的输入总是同样的文本。"""
    pb = pkg.procs[proc_name]
    body = pb.lines[1:-1]
    sends: Dict[str, bool] = {}
    recvs: Dict[str, bool] = {}
    for raw in body:
        line = raw.strip()
        if not line or line.startswith("#") or CHAN_RE.match(line) or INST_RE.match(line) or IFACE_RE.match(line):
            continue
        n = ir._parse_node(line)
        ch = n.attrs.get("channel")
        if ch in pb.chans:
            if n.op == "send":
                sends[ch] = True
            elif n.op == "receive":
                recvs[ch] = True
    used_names = {n for n, _, _ in pb.iface}
    for c in pb.chans:
        if c + RECV_SUFFIX in used_names or c + RECV_SUFFIX in pb.chans:
            raise NetError(f"{proc_name}: 通道名 {c}{RECV_SUFFIX} 已被占用")
    m = PROC_HEAD_RE.match(pb.lines[0].strip())
    iface_txt = [p for p in _split_args(m.group(2))]
    for c in pb.chans:              # 按声明的次序
        if c in sends:
            iface_txt.append(f"{c}: {pb.chan_types[c]} out")
        if c in recvs:
            iface_txt.append(f"{c}{RECV_SUFFIX}: {pb.chan_types[c]} in")
    head = f"top proc {proc_name}<{', '.join(iface_txt)}>({m.group(3)}) {{"
    out_body: List[str] = []
    for raw in body:
        line = raw.strip()
        if CHAN_RE.match(line) or INST_RE.match(line):
            continue
        mi = IFACE_RE.match(line)
        if mi:
            c = mi.group(1)
            if c in pb.chans:
                attrs = mi.group(2)
                if "direction=send" in attrs:
                    if c in sends:
                        out_body.append(raw)
                elif c in recvs:
                    out_body.append(raw.replace(f"chan_interface {c}(", f"chan_interface {c}{RECV_SUFFIX}(", 1))
                continue
            out_body.append(raw)
            continue
        if not line or line.startswith("#"):
            out_body.append(raw)
            continue
        n = ir._parse_node(line)
        ch = n.attrs.get("channel")
        if n.op == "receive" and ch in pb.chans:
            raw = re.sub(rf"\bchannel={re.escape(ch)}\b", f"channel={ch}{RECV_SUFFIX}", raw, count=1)
        out_body.append(raw)
    lines: List[str] = list(pkg.header)
    for f in pkg.fns:
        lines.append("")
        lines.extend(re.sub(r"^top\s+", "", f[0]) if i == 0 else x for i, x in enumerate(f))
    lines.append("")
    lines.append(head)
    lines.extend(out_body)
    lines.append("}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 通道操作的先后
def channel_order(text: str) -> frozenset:
    """拆出来的单 proc 里通道操作的先后关系：{(标记 u, 标记 v)}，表示某个标记为 u 的操作的结果（经 token 或
    数据，任意多步）被标记为 v 的操作用到。标记是 (通道名, "send" 或 "receive")。
    同一标记有多个节点时，要求它们对别的标记的先后一样，否则抛 NetError。"""
    pkg = ir.parse_package(text)
    nodes = pkg.proc.nodes
    ops = [n for n in nodes.values() if n.op in ("send", "receive")]
    label = {n.name: (n.attrs.get("channel"), n.op) for n in ops}
    anc: Dict[str, set] = {}

    def ancestors(name: str) -> set:
        if name in anc:
            return anc[name]
        seen, stack = set(), [name]
        while stack:
            for r in ir.node_refs(nodes[stack.pop()]):
                if r in nodes and r not in seen:
                    seen.add(r)
                    stack.append(r)
        anc[name] = seen
        return seen
    rel: Dict[tuple, set] = {}
    for v in ops:
        a = ancestors(v.name)
        for u in ops:
            if u is not v and label[u.name] != label[v.name]:
                rel.setdefault((label[u.name], label[v.name]), set()).add(u.name in a)
    for (lu, lv), seen in rel.items():
        if len(seen) > 1:
            raise NetError(f"{pkg.proc.name}: 通道 {lu[0]} 上有几个 {lu[1]} 操作或 {lv[0]} 上有几个 {lv[1]} 操作，"
                           "它们之间的先后不一致，不在支持范围内")
    order = frozenset(k for k, seen in rel.items() if True in seen)
    labels = sorted(set(label.values()))
    for i, lu in enumerate(labels):
        for lv in labels[i + 1:]:
            if (lu, lv) not in order and (lv, lu) not in order:
                raise NetError(f"{pkg.proc.name}: {lu[0]}/{lu[1]} 和 {lv[0]}/{lv[1]} 之间没有先后（token 和数据都不依赖），"
                               "XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后")
    return order


# ---------------------------------------------------------------- 两边对齐
@dataclass
class Pair:
    paths: List[Tuple[str, ...]]      # 用这一对 proc 的全部实例
    proc_a: str
    proc_b: str
    a_text: str
    b_text: str

    @property
    def key(self) -> str:
        return hashlib.sha256((hashlib.sha256(self.a_text.encode()).hexdigest() + ":" +
                               hashlib.sha256(self.b_text.encode()).hexdigest()).encode()).hexdigest()[:16]


def align(a_text: str, b_text: str) -> Tuple[List[Pair], Dict[str, object]]:
    """两边的网络对齐，返回要逐个证明的 proc 对（同样的一对只出一次）和结构信息。对不上抛 NetError。"""
    pa, pb = parse(a_text), parse(b_text)
    ia, da = elaborate(pa)
    ib, db = elaborate(pb)
    ta, tb = pa.procs[pa.top], pb.procs[pb.top]
    if ta.iface != tb.iface:
        raise NetError("两边 top 的接口通道不一样")
    pa_paths = [x.path for x in ia]
    pb_paths = [x.path for x in ib]
    if pa_paths != pb_paths and sorted(pa_paths) == sorted(pb_paths):
        raise NetError("两边实例化的次序不一样（XLS 按实例化次序轮流跑各个实例，网络里有非阻塞接收时结果跟次序有关）")
    if pa_paths != pb_paths:
        only_a = sorted(set(pa_paths) - set(pb_paths))
        only_b = sorted(set(pb_paths) - set(pa_paths))
        raise NetError(f"两边的实例不一样（只在 A: {['/'.join(p) for p in only_a][:4]}，"
                       f"只在 B: {['/'.join(p) for p in only_b][:4]}）")
    if set(da) != set(db):
        raise NetError("两边的内部通道不一样")
    if list(da) != list(db):
        raise NetError("两边内部通道声明的次序不一样")
    for g in da:
        if da[g] != db[g]:
            raise NetError(f"内部通道 {'/'.join(g[1]) or 'top'}:{g[2]} 两边声明不一样: {da[g]!r} / {db[g]!r}")
    pairs: Dict[Tuple[str, str], Pair] = {}
    cache: Dict[str, str] = {}
    orders: Dict[str, frozenset] = {}

    def order_of(tag: str, name: str, text: str) -> frozenset:
        k = tag + ":" + name
        if k not in orders:
            orders[k] = channel_order(text)
        return orders[k]

    def ext(pkg: Pkg, name: str, tag: str) -> str:
        k = tag + ":" + name
        if k not in cache:
            cache[k] = extract(pkg, name)
        return cache[k]
    for xa, xb in zip(ia, ib):
        if xa.binding != xb.binding:
            raise NetError(f"实例 {'/'.join(xa.path) or 'top'} 两边接的通道不一样")
        k = (xa.proc, xb.proc)
        if k not in pairs:
            pr = Pair(paths=[], proc_a=xa.proc, proc_b=xb.proc,
                      a_text=ext(pa, xa.proc, "A"), b_text=ext(pb, xb.proc, "B"))
            oa, ob = order_of("A", xa.proc, pr.a_text), order_of("B", xb.proc, pr.b_text)
            if oa != ob:
                diff = sorted(oa ^ ob)[:3]
                raise NetError(f"{xa.proc}: 两边通道操作的先后不一样（只在一边的: "
                               + "；".join(f"{u[0]}/{u[1]} 在 {v[0]}/{v[1]} 之前" for u, v in diff) + "）")
            pairs[k] = pr
        pairs[k].paths.append(xa.path)
    info = {"instances": len(ia), "internal_channels": len(da), "pairs": len(pairs),
            "procs_a": len(pa.procs), "procs_b": len(pb.procs)}
    return sorted(pairs.values(), key=lambda p: p.paths[0]), info


def net_record(a_text: str, b_text: str, pairs: List[Pair], mode: str, certs: List[str]) -> dict:
    """网络证书：两份 IR 的指纹，以及每一对实例 proc 的单 proc 证书放在哪（相对路径）。"""
    pa, pb = parse(a_text), parse(b_text)
    return {
        "format": NET_FORMAT,
        "a": {"sha256": pa.sha256, "top": pa.top},
        "b": {"sha256": pb.sha256, "top": pb.top},
        "mode": mode,
        "pairs": [{"instances": ["/".join(p) for p in pr.paths], "proc_a": pr.proc_a, "proc_b": pr.proc_b,
                   "a_sha256": hashlib.sha256(pr.a_text.encode()).hexdigest(),
                   "b_sha256": hashlib.sha256(pr.b_text.encode()).hexdigest(),
                   "cert": c} for pr, c in zip(pairs, certs)],
    }


# ---------------------------------------------------------------- 复查网络证书
def check_net(a_text: str, b_text: str, rec: dict, load_cert, solvers=("z3", "bitwuzla"),
              timeout_s: float = 300.0) -> dict:
    """独立复查网络证书。load_cert(相对路径) 读出一份单 proc 证书。

    重新展开两边、重新对齐、重新拆出每一对单 proc（拆法是确定的），核对证书里记的指纹，
    再用 check.check_certificate 逐对复查。全部通过要求：每一对两个求解器都确认（level == "all"）、
    conflict_free 为真、obs_recv 为真、mode 和网络证书一致。"""
    from . import check as check_mod
    out = {"ok": False, "pairs": [], "reason": ""}
    if rec.get("format") != NET_FORMAT:
        raise NetError(f"网络证书格式不认识: {rec.get('format')!r}")
    for tag, text in (("a", a_text), ("b", b_text)):
        if rec[tag]["sha256"] != hashlib.sha256(text.encode()).hexdigest():
            raise NetError(f"网络证书里 {tag} 的 sha256 和给的 IR 文件对不上")
    mode = rec.get("mode")
    pairs, info = align(a_text, b_text)
    out["info"] = info
    want = {(p["proc_a"], p["proc_b"]): p for p in rec.get("pairs", [])}
    if len(want) != len(rec.get("pairs", [])) or set(want) != {(p.proc_a, p.proc_b) for p in pairs}:
        raise NetError("网络证书列的实例 proc 对和重新展开的结果不一样")
    ok = True
    for pr in pairs:
        ent = want[(pr.proc_a, pr.proc_b)]
        if ent["instances"] != ["/".join(x) for x in pr.paths]:
            raise NetError(f"{pr.proc_a}: 网络证书列的实例和重新展开的结果不一样")
        if (ent["a_sha256"] != hashlib.sha256(pr.a_text.encode()).hexdigest()
                or ent["b_sha256"] != hashlib.sha256(pr.b_text.encode()).hexdigest()):
            raise NetError(f"{pr.proc_a}: 拆出来的单 proc 和网络证书记的指纹对不上")
        cert = load_cert(ent["cert"])
        r = {"proc_a": pr.proc_a, "proc_b": pr.proc_b, "instances": ent["instances"]}
        if cert.get("mode") != mode or cert.get("obs_recv") is not True:
            r.update(status="REJECTED", why="单 proc 证书的 mode 和网络证书不一致，或没有比较「收没收走」")
            ok = False
        else:
            try:
                ck = check_mod.check_certificate(pr.a_text, pr.b_text, cert, solvers=solvers, timeout_s=timeout_s)
            except check_mod.CertError as e:
                r.update(status="REJECTED", why=str(e))
                ok = False
            else:
                r.update(level=ck["level"], refuted=ck["refuted"], conflict_free=ck["conflict_free"])
                if ck["refuted"]:
                    r["status"] = "REJECTED"
                    ok = False
                elif ck["level"] != "all" or ck["conflict_free"] is not True:
                    r["status"] = "NOT CONFIRMED"
                    ok = False
                else:
                    r["status"] = "CERTIFIED"
        out["pairs"].append(r)
    out["ok"] = ok
    return out
