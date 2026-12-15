"""XLS proc 一次激活的语义。

同一套代码跑在两种后端上：
  Concrete  —— 用 Python 整数算，做随机模拟和反例回放；
  Z3Backend —— 生成 z3 位向量公式，做证明和找差异。

环境模型（和 XLS 官方 UnrollProcToFunction 一致，另加"接收是否发生"这项观测）：
  - 每次激活，每个接收通道给一个数据值；通道上若有非阻塞接收，再给一个 1 位 valid。
  - 阻塞接收：谓词成立就收到数据，否则得到 0。
  - 非阻塞接收：谓词成立且 valid=1 才收到，否则数据为 0、有效位为 0。
  - 发送：谓词成立就发。
  - state_read 的谓词不成立时读到 0。
  - next_value 谓词都不成立时状态保持。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import ir
from .ir import Unsupported


# ================================================================ 后端
class Concrete:
    name = "concrete"

    @staticmethod
    def mask(w):
        return (1 << w) - 1

    def const(self, w, v):
        return v & ((1 << w) - 1)

    def as_const(self, t):
        return t

    def add(self, a, b, w):
        return (a + b) & self.mask(w)

    def sub(self, a, b, w):
        return (a - b) & self.mask(w)

    def mul(self, a, b, w):
        return (a * b) & self.mask(w)

    def udiv(self, a, b, w):  # b != 0 由上层保证
        return a // b if b else 0

    def urem(self, a, b, w):
        return a % b if b else 0

    def and_(self, a, b, w):
        return a & b

    def or_(self, a, b, w):
        return a | b

    def xor(self, a, b, w):
        return a ^ b

    def not_(self, a, w):
        return a ^ self.mask(w)

    def shl(self, a, s, w):
        return (a << s) & self.mask(w) if s < w else 0

    def lshr(self, a, s, w):
        return a >> s if s < w else 0

    def ashr(self, a, s, w):
        sign = a >> (w - 1)
        if s >= w:
            return self.mask(w) if sign else 0
        r = a >> s
        if sign:
            r |= self.mask(w) ^ self.mask(w - s)
        return r

    def eq(self, a, b, w):
        return 1 if a == b else 0

    def ult(self, a, b, w):
        return 1 if a < b else 0

    def slt(self, a, b, w):
        sa = a - (1 << w) if a >> (w - 1) else a
        sb = b - (1 << w) if b >> (w - 1) else b
        return 1 if sa < sb else 0

    def ite(self, c, a, b, w):
        return a if c else b

    def extract(self, a, hi, lo, w):
        return (a >> lo) & self.mask(hi - lo + 1)

    def concat(self, a, wa, b, wb):
        return (a << wb) | b


class Z3Backend:
    name = "z3"

    def __init__(self, canon: bool = False, uf: bool = False):
        """canon: 加、乘、与、或、异或、相等这些"两个操作数可以对调"的运算，生成式子时把两个操作数
        按固定次序排好。优化器常把操作数对调，对调前后的式子在求解器眼里不是同一个，而位级上证
        a*b == b*a 很慢；排好以后两边就是同一个式子。只改写法，不改含义。
        uf: 两个操作数都不是常数的宽乘法、除法、取余写成未解释函数（见 _uf_app）。"""
        import z3
        self.z3 = z3
        self._c = Concrete()
        self.canon = canon
        self.uf = uf
        self._ufs: Dict[Tuple[str, int], Any] = {}

    def _uf_app(self, name: str, w: int, a, b):
        """把一次宽乘/除/取余写成"未解释函数"f(a, b)：只知道同样的输入给出同样的输出。
        两边用的是同一个 f，所以在这种写法下证出来的等价，对真正的乘除法（f 的一种取法）也成立；
        反过来证不出来不说明什么，调用方会回到精确写法。"""
        f = self._ufs.get((name, w))
        if f is None:
            s = self.z3.BitVecSort(w)
            f = self._ufs[(name, w)] = self.z3.Function(f"uf.{name}.{w}", s, s, s)
        return f(a, b)

    def _abstract(self, a, b, w) -> bool:
        return self.uf and w >= UF_MIN_WIDTH and self.as_const(a) is None and self.as_const(b) is None

    def const(self, w, v):
        return self.z3.BitVecVal(v & ((1 << w) - 1), w)

    def as_const(self, t):
        if self.z3.is_bv_value(t):
            return t.as_long()
        return None

    def _fold2(self, name, a, b, w, build):
        ca, cb = self.as_const(a), self.as_const(b)
        if ca is not None and cb is not None:
            return self.const(w, getattr(self._c, name)(ca, cb, w))
        return build()

    def add(self, a, b, w):
        if self.as_const(b) == 0:
            return a
        if self.as_const(a) == 0:
            return b
        if self.canon and a.get_id() > b.get_id():
            a, b = b, a
        return self._fold2("add", a, b, w, lambda: a + b)

    def sub(self, a, b, w):
        if self.as_const(b) == 0:
            return a
        return self._fold2("sub", a, b, w, lambda: a - b)

    def mul(self, a, b, w):
        if (self.canon or self.uf) and a.get_id() > b.get_id():
            a, b = b, a
        if self._abstract(a, b, w):
            # 乘法可以对调操作数，未解释函数不知道这一点。按 id 排序只能让"字面相同"的一对操作数排成
            # 同一个次序；两边的操作数常常只是"值相等、写法不同"，各自排出来的次序可能相反。
            # 所以写成 f(小的, 大的)（按无符号数值比）：不管原来谁先谁后，得到的都是同一个值。
            if a.eq(b):
                return self._uf_app("mul", w, a, a)
            le = self.z3.ULE(a, b)
            return self._uf_app("mul", w, self.z3.If(le, a, b), self.z3.If(le, b, a))
        return self._fold2("mul", a, b, w, lambda: a * b)

    def udiv(self, a, b, w):
        if self._abstract(a, b, w):
            return self._uf_app("udiv", w, a, b)
        return self._fold2("udiv", a, b, w, lambda: self.z3.UDiv(a, b))

    def urem(self, a, b, w):
        if self._abstract(a, b, w):
            return self._uf_app("urem", w, a, b)
        return self._fold2("urem", a, b, w, lambda: self.z3.URem(a, b))

    def and_(self, a, b, w):
        ca, cb = self.as_const(a), self.as_const(b)
        full = (1 << w) - 1
        if ca == 0 or cb == 0:
            return self.const(w, 0)
        if ca == full:
            return b
        if cb == full:
            return a
        if self.canon and a.get_id() > b.get_id():
            a, b = b, a
        return self._fold2("and_", a, b, w, lambda: a & b)

    def or_(self, a, b, w):
        ca, cb = self.as_const(a), self.as_const(b)
        full = (1 << w) - 1
        if ca == full or cb == full:
            return self.const(w, full)
        if ca == 0:
            return b
        if cb == 0:
            return a
        if self.canon and a.get_id() > b.get_id():
            a, b = b, a
        return self._fold2("or_", a, b, w, lambda: a | b)

    def xor(self, a, b, w):
        if self.as_const(a) == 0:
            return b
        if self.as_const(b) == 0:
            return a
        if self.canon and a.get_id() > b.get_id():
            a, b = b, a
        return self._fold2("xor", a, b, w, lambda: a ^ b)

    def not_(self, a, w):
        ca = self.as_const(a)
        if ca is not None:
            return self.const(w, ca ^ ((1 << w) - 1))
        return ~a

    def shl(self, a, s, w):
        return self._fold2("shl", a, s, w, lambda: a << s)

    def lshr(self, a, s, w):
        return self._fold2("lshr", a, s, w, lambda: self.z3.LShR(a, s))

    def ashr(self, a, s, w):
        return self._fold2("ashr", a, s, w, lambda: a >> s)

    def _b(self, cond):
        return self.z3.If(cond, self.z3.BitVecVal(1, 1), self.z3.BitVecVal(0, 1))

    def eq(self, a, b, w):
        ca, cb = self.as_const(a), self.as_const(b)
        if ca is not None and cb is not None:
            return self.const(1, 1 if ca == cb else 0)
        if a.eq(b):
            return self.const(1, 1)
        if w == 1:
            if cb == 1:
                return a
            if ca == 1:
                return b
        if self.canon and a.get_id() > b.get_id():
            a, b = b, a
        return self._b(a == b)

    def ult(self, a, b, w):
        ca, cb = self.as_const(a), self.as_const(b)
        if ca is not None and cb is not None:
            return self.const(1, self._c.ult(ca, cb, w))
        return self._b(self.z3.ULT(a, b))

    def slt(self, a, b, w):
        ca, cb = self.as_const(a), self.as_const(b)
        if ca is not None and cb is not None:
            return self.const(1, self._c.slt(ca, cb, w))
        return self._b(a < b)

    def ite(self, c, a, b, w):
        cc = self.as_const(c)
        if cc is not None:
            return a if cc else b
        if a.eq(b):
            return a
        return self.z3.If(c == 1, a, b)

    def extract(self, a, hi, lo, w):
        ca = self.as_const(a)
        if ca is not None:
            return self.const(hi - lo + 1, ca >> lo)
        if lo == 0 and hi == w - 1:
            return a
        return self.z3.Extract(hi, lo, a)

    def concat(self, a, wa, b, wb):
        ca, cb = self.as_const(a), self.as_const(b)
        if ca is not None and cb is not None:
            return self.const(wa + wb, (ca << wb) | cb)
        return self.z3.Concat(a, b)

    # ---------- 整数组（见 SArr）。多维 = 数组套数组，外层在前。
    def arr_sort(self, dims, ew):
        s = self.z3.BitVecSort(ew)
        for n in reversed(dims):
            s = self.z3.ArraySort(self.z3.BitVecSort(index_width(n)), s)
        return s

    def arr_var(self, name, dims, ew):
        return self.z3.Const(name, self.arr_sort(dims, ew))

    def arr_zero(self, dims, ew):
        t = self.z3.BitVecVal(0, ew)
        for n in reversed(dims):
            t = self.z3.K(self.z3.BitVecSort(index_width(n)), t)
        return t

    def select(self, a, i):
        return self.z3.Select(a, i)

    def store(self, a, i, v):
        return self.z3.Store(a, i, v)


UF_MIN_WIDTH = 8     # 位宽不小于这个数的乘除法才值得抽象成未解释函数


def index_width(n: int) -> int:
    """n 个元素的数组在求解器里用几位下标。"""
    return max(1, (n - 1).bit_length())


# ================================================================ 值
class Bits:
    __slots__ = ("w", "t")

    def __init__(self, w, t):
        self.w = w
        self.t = t  # w==0 时为 None


class Tup:
    __slots__ = ("items",)

    def __init__(self, items):
        self.items = items


class Arr:
    __slots__ = ("items",)

    def __init__(self, items):
        self.items = items


class SArr:
    """整个数组当成求解器里的一个"数组"项，不摊开成一个个元素。只在符号后端出现，
    而且只有调用方把状态里的大数组这样放进来时才会出现（见 build_with_arrays）。

    dims: 各维元素个数，外层在前；ew: 最里层元素位宽；t: 求解器的数组项（多维 = 数组套数组）。
    每一维的下标位宽是 index_width(n)。n 不是 2 的幂时，下标 n..2**位宽-1 这些"影子格"
    读不到（越界读按 XLS 规则读最后一个真元素）、也写不到（越界写无效），所以它们的内容不影响任何结果。
    """
    __slots__ = ("dims", "ew", "t")

    def __init__(self, dims, ew, t):
        self.dims = tuple(dims)
        self.ew = ew
        self.t = t

    @property
    def w(self):          # 给"比较两个值形状是否相同"用，和 Bits.w 对应
        return ("arr", self.dims, self.ew)


class Tok:
    __slots__ = ()


TOK = Tok()


def leaves(v) -> List[Bits]:
    """把结构化的值摊平成位向量叶子（跳过 token 和 0 位宽）。整数组（SArr）算一个叶子。"""
    out: List[Bits] = []
    stack = [v]
    while stack:
        x = stack.pop()
        if isinstance(x, Bits):
            if x.w:
                out.append(x)
        elif isinstance(x, (Tup, Arr)):
            stack.extend(reversed(x.items))
        elif isinstance(x, SArr):
            out.append(x)
    return out


def replace_leaves(v, it):
    """按 v 的形状重建一个值，位向量叶子依次换成迭代器 it 给的项（跳过 token 和 0 位宽）。"""
    if isinstance(v, Bits):
        return Bits(v.w, next(it)) if v.w else v
    if isinstance(v, (Tup, Arr)):
        return type(v)([replace_leaves(x, it) for x in v.items])
    if isinstance(v, SArr):
        return SArr(v.dims, v.ew, next(it))
    return v


def bits_array_shape(t: ir.Type):
    """t 是"元素为位向量的数组"（可以多维）时返回 (各维元素个数, 元素位宽)，否则 None。"""
    if t[0] != "array":
        return None
    dims = []
    while t[0] == "array":
        dims.append(t[2])
        t = t[1]
    if t[0] != "bits" or t[1] == 0 or 0 in dims:
        return None
    return tuple(dims), t[1]


def array_slots(t: ir.Type, min_elems: int, pos: Optional[List[int]] = None, out=None):
    """类型 t 里够大的位向量数组（元素总数 >= min_elems，取最外层）在叶子序列里的位置。

    返回 [(第一个叶子的序号, 各维元素个数, 元素位宽)]，叶子序号的数法和 type_leaves 一致。
    """
    pos = [0] if pos is None else pos
    out = [] if out is None else out
    k = t[0]
    if k == "bits":
        pos[0] += 1 if t[1] else 0
    elif k == "tuple":
        for tt in t[1]:
            array_slots(tt, min_elems, pos, out)
    elif k == "array":
        shape = bits_array_shape(t)
        if shape is not None:
            cnt = 1
            for n in shape[0]:
                cnt *= n
            if cnt >= min_elems:
                out.append((pos[0], shape[0], shape[1]))
            pos[0] += cnt
        else:
            for _ in range(t[2]):
                array_slots(t[1], min_elems, pos, out)
    return out


def build_with_arrays(t: ir.Type, it, pos: List[int], slots: Dict[int, "SArr"]):
    """和 build_from_leaves 一样按类型重建值，但 slots（{第一个叶子的序号: SArr}）指到的数组
    整个用给定的 SArr 代替（对应的那些叶子项从 it 里取出来丢掉）。pos: [当前叶子序号]。"""
    k = t[0]
    if k == "bits":
        if not t[1]:
            return Bits(0, None)
        pos[0] += 1
        return Bits(t[1], next(it))
    if k == "token":
        return TOK
    if k == "tuple":
        return Tup([build_with_arrays(tt, it, pos, slots) for tt in t[1]])
    a = slots.get(pos[0])
    if a is not None and bits_array_shape(t) == (a.dims, a.ew):
        cnt = 1
        for n in a.dims:
            cnt *= n
        for _ in range(cnt):
            next(it)
        pos[0] += cnt
        return a
    return Arr([build_with_arrays(t[1], it, pos, slots) for _ in range(t[2])])


def type_leaves(t: ir.Type, path=()) -> List[Tuple[tuple, int]]:
    """类型的叶子清单：[(路径, 位宽)]，顺序和 leaves() 一致。"""
    k = t[0]
    if k == "bits":
        return [(path, t[1])] if t[1] else []
    if k == "token":
        return []
    out = []
    if k == "tuple":
        for i, tt in enumerate(t[1]):
            out += type_leaves(tt, path + (i,))
    else:
        for i in range(t[2]):
            out += type_leaves(t[1], path + (i,))
    return out


def build_from_leaves(t: ir.Type, it):
    """按类型从叶子迭代器重建值。it 产出 Bits.t。"""
    k = t[0]
    if k == "bits":
        return Bits(t[1], next(it) if t[1] else None)
    if k == "token":
        return TOK
    if k == "tuple":
        return Tup([build_from_leaves(tt, it) for tt in t[1]])
    return Arr([build_from_leaves(t[1], it) for _ in range(t[2])])


# ================================================================ 求值
@dataclass
class StepResult:
    next_state: Dict[str, Any]
    sends: Dict[str, Tuple[Any, Any]]      # 通道 -> (fired 1 位, 数据值；未发送时数据清零)
    recvs: Dict[str, Any]                  # 通道 -> 本次激活是否消费了数据（1 位）
    assert_ok: Any                         # 1 位：本次激活所有断言都成立
    n_asserts: int
    notes: List[str] = field(default_factory=list)
    # 模型管不了的情况，每项 1 位：同一次激活里同一通道两次发送（"send:通道"）、
    # 两次接收（"recv:通道"）、同一状态元素两个 next_value 同时生效（"next:元素"）。
    # 只列出静态上有两个以上节点的项。这些位为 1 时本模型的结论不作数。
    conflicts: Dict[str, Any] = field(default_factory=dict)


class Evaluator:
    def __init__(self, be, pkg: ir.Package):
        self.be = be
        self.pkg = pkg
        self._proc_order = ir.topo_order(pkg.proc.nodes, pkg.proc.order)
        self._fn_order: Dict[str, List[str]] = {}
        self._asserts: List[Any] = []
        # 钩子：每算完一个节点调用 hook(key, node, value) -> value，返回值代替原值往下传。
        # proc 顶层节点的 key 是节点名；函数内部节点的 key 带调用路径前缀：
        #   invoke 用 "<节点名>/"，counted_for 用 "<节点名>#<第几圈>/"，map 用 "<节点名>@<下标>/"。
        self._hook = None
        self._path = ""
        self._lit_cache: Dict[int, Any] = {}
        self.one = be.const(1, 1)
        self.zero = be.const(1, 0)

    # ---------- 位向量小工具
    def B(self, w, v):
        return Bits(w, self.be.const(w, v) if w else None)

    def zero_of(self, t: ir.Type):
        k = t[0]
        if k == "bits":
            return self.B(t[1], 0)
        if k == "token":
            return TOK
        if k == "tuple":
            return Tup([self.zero_of(x) for x in t[1]])
        return Arr([self.zero_of(t[1]) for _ in range(t[2])])

    def lit(self, t: ir.Type, v):
        k = t[0]
        if k == "bits":
            return self.B(t[1], v)
        if k == "token":
            return TOK
        if k == "tuple":
            return Tup([self.lit(tt, vv) for tt, vv in zip(t[1], v)])
        return Arr([self.lit(t[1], vv) for vv in v])

    def b_and(self, a, b):
        return self.be.and_(a, b, 1)

    def b_or(self, a, b):
        return self.be.or_(a, b, 1)

    def b_not(self, a):
        return self.be.not_(a, 1)

    def zext(self, x: Bits, nw):
        if nw == x.w:
            return x
        if nw < x.w:
            return self.slice(x, 0, nw)
        if x.w == 0:
            return self.B(nw, 0)
        return Bits(nw, self.be.concat(self.be.const(nw - x.w, 0), nw - x.w, x.t, x.w))

    def sext(self, x: Bits, nw):
        if nw == x.w:
            return x
        if nw < x.w:
            return self.slice(x, 0, nw)
        if x.w == 0:
            return self.B(nw, 0)
        sign = self.be.extract(x.t, x.w - 1, x.w - 1, x.w)
        ext = self.be.ite(sign, self.be.const(nw - x.w, -1), self.be.const(nw - x.w, 0), nw - x.w)
        return Bits(nw, self.be.concat(ext, nw - x.w, x.t, x.w))

    def slice(self, x: Bits, start, width):
        if width == 0:
            return Bits(0, None)
        if start + width > x.w:
            raise Unsupported(f"bit_slice 越界: start={start} width={width} w={x.w}")
        return Bits(width, self.be.extract(x.t, start + width - 1, start, x.w))

    def concat(self, parts: List[Bits]):
        """parts[0] 是最高位。"""
        w, t = 0, None
        for p in parts:
            if p.w == 0:
                continue
            if w == 0:
                w, t = p.w, p.t
            else:
                t = self.be.concat(t, w, p.t, p.w)
                w += p.w
        return Bits(w, t)

    def bit(self, x: Bits, i):
        return self.be.extract(x.t, i, i, x.w)

    def nonzero(self, x: Bits):
        if x.w == 0:
            return self.zero
        return self.b_not(self.be.eq(x.t, self.be.const(x.w, 0), x.w))

    def eq_const(self, x: Bits, k: int):
        """x == k（k 超出 x 位宽时恒假）。"""
        if x.w == 0:
            return self.one if k == 0 else self.zero
        if k >> x.w:
            return self.zero
        return self.be.eq(x.t, self.be.const(x.w, k), x.w)

    def ite(self, c, a, b):
        if isinstance(a, Bits):
            if a.w == 0:
                return a
            return Bits(a.w, self.be.ite(c, a.t, b.t, a.w))
        if isinstance(a, Tok):
            return TOK
        if isinstance(a, SArr) or isinstance(b, SArr):
            ref = a if isinstance(a, SArr) else b
            a, b = self.to_sarr(a, ref.dims, ref.ew), self.to_sarr(b, ref.dims, ref.ew)
            return SArr(ref.dims, ref.ew, self.be.ite(c, a.t, b.t, 0))
        cls = type(a)
        return cls([self.ite(c, x, y) for x, y in zip(a.items, b.items)])

    # ---------- 整数组（SArr）
    def _sarr_idx(self, n: int, idx: Bits):
        """把 XLS 的下标规整成 n 元数组项的下标。返回 (下标项, "在界内"1 位)。
        恒在界内时第二项是常数 1；恒越界时第一项是 None、第二项是常数 0。"""
        be = self.be
        iw = index_width(n)
        if idx.w == 0:
            return be.const(iw, 0), self.one
        kc = be.as_const(idx.t)
        if kc is not None:
            return (be.const(iw, kc), self.one) if kc < n else (None, self.zero)
        if idx.w <= iw:
            i = self.zext(idx, iw).t
            inb = self.one if (1 << idx.w) <= n else be.ult(i, be.const(iw, n), iw)
        else:
            inb = be.ult(idx.t, be.const(idx.w, n), idx.w)
            i = be.extract(idx.t, iw - 1, 0, idx.w)
        return i, inb

    def _sarr_index(self, arr: SArr, idxs: List[Bits]):
        """读：每一维越界就读这一维的最后一个元素。下标没给全时得到里层的整数组。"""
        be = self.be
        if len(idxs) > len(arr.dims):
            raise Unsupported("array_index 的下标个数超过数组维数")
        t, dims = arr.t, arr.dims
        for idx in idxs:
            n = dims[0]
            i, inb = self._sarr_idx(n, idx)
            last = be.const(index_width(n), n - 1)
            if i is None:
                i = last
            elif be.as_const(inb) != 1:
                i = be.ite(inb, i, last, 0)
            t = be.select(t, i)
            dims = dims[1:]
        return SArr(dims, arr.ew, t) if dims else Bits(arr.ew, t)

    def _sarr_update(self, arr: SArr, value, idxs: List[Bits]) -> SArr:
        """写：任何一维越界就整个不变。"""
        be = self.be
        if not idxs:
            return self.to_sarr(value, arr.dims, arr.ew)
        if len(idxs) > len(arr.dims):
            raise Unsupported("array_update 的下标个数超过数组维数")
        i, inb = self._sarr_idx(arr.dims[0], idxs[0])
        if i is None:
            return arr
        if len(arr.dims) == 1:
            if not isinstance(value, Bits) or value.w != arr.ew:
                raise Unsupported("array_update 写入的值和元素类型对不上")
            new = value.t
        else:
            inner = SArr(arr.dims[1:], arr.ew, be.select(arr.t, i))
            new = self._sarr_update(inner, value, idxs[1:]).t
        t = be.store(arr.t, i, new)
        if be.as_const(inb) != 1:
            t = be.ite(inb, t, arr.t, 0)
        return SArr(arr.dims, arr.ew, t)

    def to_sarr(self, v, dims, ew) -> SArr:
        """把值变成整数组：已经是就原样返回；是逐元素的数组就从全 0 数组起一个个写进去
        （影子格因此是 0；本来就是 0 的元素不用写）。"""
        if isinstance(v, SArr):
            if v.dims != tuple(dims) or v.ew != ew:
                raise Unsupported("两个数组形状不一样")
            return v
        be = self.be
        if not isinstance(v, Arr) or len(v.items) != dims[0]:
            raise Unsupported("两个数组形状不一样")
        t = be.arr_zero(dims, ew)
        iw = index_width(dims[0])
        for k, item in enumerate(v.items):
            if len(dims) == 1:
                if not isinstance(item, Bits) or item.w != ew:
                    raise Unsupported("两个数组形状不一样")
                if be.as_const(item.t) == 0:
                    continue
                x = item.t
            else:
                x = self.to_sarr(item, dims[1:], ew).t
            t = be.store(t, be.const(iw, k), x)
        return SArr(dims, ew, t)

    def _items(self, v):
        """数组值的各个元素（整数组就逐个读出来，只展开最外面一维）。"""
        if isinstance(v, SArr):
            iw = index_width(v.dims[0])
            return [self._sarr_index(v, [self.B(iw, k)]) for k in range(v.dims[0])]
        return v.items

    def expand_all(self, v):
        """把值里所有整数组都展开成逐元素的数组。"""
        if isinstance(v, SArr):
            return Arr([self.expand_all(x) for x in self._items(v)])
        if isinstance(v, (Tup, Arr)):
            return type(v)([self.expand_all(x) for x in v.items])
        return v

    def split_state_value(self, t: ir.Type, v, pos: List[int], shapes: Dict[int, tuple],
                          terms: List[Any], arrs: Dict[int, Any]):
        """build_with_arrays 的反方向：按类型把值摊平。shapes（{第一个叶子的序号: (dims, ew)}）指到的
        数组整个记成 arrs[序号] = 数组项（不是整数组就转成整数组），terms 里对应的叶子位置放 None；
        其余叶子的项依次追加进 terms（碰到整数组就展开）。"""
        k = t[0]
        if k == "bits":
            if t[1]:
                terms.append(v.t)
                pos[0] += 1
            return
        if k == "token":
            return
        if k == "tuple":
            for tt, x in zip(t[1], v.items):
                self.split_state_value(tt, x, pos, shapes, terms, arrs)
            return
        shape = shapes.get(pos[0])
        if shape is not None and bits_array_shape(t) == shape:
            arrs[pos[0]] = self.to_sarr(v, shape[0], shape[1]).t
            cnt = 1
            for n in shape[0]:
                cnt *= n
            terms.extend([None] * cnt)
            pos[0] += cnt
            return
        for x in self._items(v):
            self.split_state_value(t[1], x, pos, shapes, terms, arrs)

    def veq(self, a, b):
        """结构化相等，返回 1 位。"""
        la, lb = leaves(a), leaves(b)
        if any(isinstance(x, SArr) for x in la) or any(isinstance(x, SArr) for x in lb):
            la, lb = leaves(self.expand_all(a)), leaves(self.expand_all(b))
        if len(la) != len(lb):
            raise Unsupported("比较两个形状不同的值")
        r = self.one
        for x, y in zip(la, lb):
            if x.w != y.w:
                raise Unsupported("比较两个位宽不同的值")
            r = self.b_and(r, self.be.eq(x.t, y.t, x.w))
        return r

    def vor(self, a, b):
        if isinstance(a, Bits):
            if a.w == 0:
                return a
            return Bits(a.w, self.be.or_(a.t, b.t, a.w))
        if isinstance(a, Tok):
            return TOK
        if isinstance(a, SArr) or isinstance(b, SArr):
            a, b = self.expand_all(a), self.expand_all(b)
        return type(a)([self.vor(x, y) for x, y in zip(a.items, b.items)])

    def gate(self, c, v):
        return self.ite(c, v, self._zero_like(v))

    def _zero_like(self, v):
        if isinstance(v, Bits):
            return self.B(v.w, 0)
        if isinstance(v, Tok):
            return TOK
        if isinstance(v, SArr):
            return SArr(v.dims, v.ew, self.be.arr_zero(v.dims, v.ew))
        return type(v)([self._zero_like(x) for x in v.items])

    def _shift_amt(self, amt: Bits, w):
        """把任意位宽的移位量规整成 w 位；过大时饱和成全 1（>= w）。"""
        if amt.w == 0:
            return self.be.const(w, 0)
        if amt.w == w:
            return amt.t
        if amt.w < w:
            return self.zext(amt, w).t
        hi = self.slice(amt, w, amt.w - w)
        lo = self.slice(amt, 0, w)
        return self.be.ite(self.nonzero(hi), self.be.const(w, -1), lo.t, w)

    def _shift_ge(self, amt: Bits, w):
        """移位量 >= w ?（1 位）。用于 w 不是 2 的幂、全 1 饱和不够的情况。"""
        if amt.w == 0:
            return self.zero
        aw = max(amt.w, w.bit_length())
        a = self.zext(amt, aw)
        return self.b_not(self.be.ult(a.t, self.be.const(aw, w), aw))

    # ---------- 单个操作
    def _binop_bits(self, n, vals, f):
        a, b = vals[0], vals[1]
        if a.w == 0:
            return a
        return Bits(a.w, f(a.t, b.t, a.w))

    def _nary(self, vals, f, invert=False):
        acc = vals[0]
        for v in vals[1:]:
            if acc.w:
                acc = Bits(acc.w, f(acc.t, v.t, acc.w))
        if invert and acc.w:
            acc = Bits(acc.w, self.be.not_(acc.t, acc.w))
        return acc

    def _cmp(self, kind, a: Bits, b: Bits):
        w = a.w
        if w == 0:
            return Bits(1, self.one if kind in ("ule", "uge", "sle", "sge") else self.zero)
        be = self.be
        if kind == "ult":
            r = be.ult(a.t, b.t, w)
        elif kind == "ugt":
            r = be.ult(b.t, a.t, w)
        elif kind == "ule":
            r = self.b_not(be.ult(b.t, a.t, w))
        elif kind == "uge":
            r = self.b_not(be.ult(a.t, b.t, w))
        elif kind == "slt":
            r = be.slt(a.t, b.t, w)
        elif kind == "sgt":
            r = be.slt(b.t, a.t, w)
        elif kind == "sle":
            r = self.b_not(be.slt(b.t, a.t, w))
        else:
            r = self.b_not(be.slt(a.t, b.t, w))
        return Bits(1, r)

    def _array_index(self, arr, idxs: List[Bits]):
        if not idxs:
            return arr
        if isinstance(arr, SArr):
            return self._sarr_index(arr, idxs)
        idx, rest = idxs[0], idxs[1:]
        items = arr.items
        kc = 0 if idx.w == 0 else self.be.as_const(idx.t)
        if kc is not None:      # 下标是常数：直接取（越界取最后一个），和下面的逐个比较结果相同
            return self._array_index(items[kc if kc < len(items) else -1], rest)
        res = self._array_index(items[-1], rest)
        for k in range(len(items) - 2, -1, -1):
            c = self.eq_const(idx, k)
            if self.be.as_const(c) == 0:
                continue
            res = self.ite(c, self._array_index(items[k], rest), res)
        return res

    def _array_update(self, arr, value, idxs: List[Bits]):
        if not idxs:
            return value
        if isinstance(arr, SArr):
            return self._sarr_update(arr, value, idxs)
        idx, rest = idxs[0], idxs[1:]
        kc = 0 if idx.w == 0 else self.be.as_const(idx.t)
        if kc is not None:      # 下标是常数：只换那一个（越界则原样），和下面的逐个比较结果相同
            if kc >= len(arr.items):
                return arr
            out = list(arr.items)
            out[kc] = self._array_update(out[kc], value, rest)
            return Arr(out)
        out = []
        for k, item in enumerate(arr.items):
            c = self.eq_const(idx, k)
            if self.be.as_const(c) == 0:
                out.append(item)
            else:
                out.append(self.ite(c, self._array_update(item, value, rest), item))
        return Arr(out)

    def _mul(self, n, a: Bits, b: Bits, signed):
        w = n.type[1]
        if w == 0:
            return Bits(0, None)
        ext = self.sext if signed else self.zext
        return Bits(w, self.be.mul(ext(a, w).t, ext(b, w).t, w))

    def _divmod(self, op, a: Bits, b: Bits):
        w = a.w
        if w == 0:
            return a
        be = self.be
        bz = be.eq(b.t, be.const(w, 0), w)
        if op == "udiv":
            return Bits(w, be.ite(bz, be.const(w, -1), be.udiv(a.t, b.t, w), w))
        if op == "umod":
            return Bits(w, be.ite(bz, be.const(w, 0), be.urem(a.t, b.t, w), w))
        # 有符号：取绝对值做无符号除法再修符号（向零取整，余数跟被除数符号）
        sa = be.extract(a.t, w - 1, w - 1, w)
        sb = be.extract(b.t, w - 1, w - 1, w)
        ua = be.ite(sa, be.sub(be.const(w, 0), a.t, w), a.t, w)
        ub = be.ite(sb, be.sub(be.const(w, 0), b.t, w), b.t, w)
        if op == "sdiv":
            q = be.udiv(ua, ub, w)
            neg = be.xor(sa, sb, 1)
            q = be.ite(neg, be.sub(be.const(w, 0), q, w), q, w)
            maxpos = be.const(w, (1 << (w - 1)) - 1)
            minneg = be.const(w, 1 << (w - 1))
            return Bits(w, be.ite(bz, be.ite(sa, minneg, maxpos, w), q, w))
        if op == "smod":
            r = be.urem(ua, ub, w)
            r = be.ite(sa, be.sub(be.const(w, 0), r, w), r, w)
            return Bits(w, be.ite(bz, be.const(w, 0), r, w))
        raise Unsupported(op)

    # ---------- 节点求值（proc 和 fn 共用）
    def _eval_node(self, n: ir.Node, env: Dict[str, Any], ctx) -> Any:
        be = self.be
        op = n.op
        V = [env[o] for o in n.operands]
        A = n.attrs

        if op == "literal":
            v = self._lit_cache.get(id(n))       # 字面量只解析一次（值对象不会被就地修改）
            if v is None:
                v = self._lit_cache[id(n)] = self.lit(n.type, ir.parse_value(A["value"], n.type))
            return v
        if op == "param":
            return env["__param__" + A.get("name", n.name)]
        if op in ("identity",):
            return V[0]
        if op in ("after_all", "min_delay"):
            return TOK
        if op in ("trace", "cover"):
            return TOK if n.type[0] == "token" else self.zero_of(n.type)
        if op == "assert":
            self._asserts.append(V[1].t)
            return TOK

        if op in ("and", "or", "xor", "nand", "nor"):
            f = {"and": be.and_, "nand": be.and_, "or": be.or_, "nor": be.or_, "xor": be.xor}[op]
            return self._nary(V, f, invert=op in ("nand", "nor"))
        if op == "not":
            return Bits(V[0].w, be.not_(V[0].t, V[0].w)) if V[0].w else V[0]
        if op == "add":
            return self._binop_bits(n, V, be.add)
        if op == "sub":
            return self._binop_bits(n, V, be.sub)
        if op == "neg":
            return Bits(V[0].w, be.sub(be.const(V[0].w, 0), V[0].t, V[0].w)) if V[0].w else V[0]
        if op == "umul":
            return self._mul(n, V[0], V[1], False)
        if op == "smul":
            return self._mul(n, V[0], V[1], True)
        if op in ("udiv", "umod", "sdiv", "smod"):
            return self._divmod(op, V[0], V[1])
        if op == "eq":
            return Bits(1, self.veq(V[0], V[1]))
        if op == "ne":
            return Bits(1, self.b_not(self.veq(V[0], V[1])))
        if op in ("ult", "ule", "ugt", "uge", "slt", "sle", "sgt", "sge"):
            return self._cmp(op, V[0], V[1])
        if op in ("shll", "shrl", "shra"):
            x, amt = V[0], V[1]
            w = x.w
            if w == 0:
                return x
            s = self._shift_amt(amt, w)
            ge = self._shift_ge(amt, w)
            if op == "shll":
                return Bits(w, be.ite(ge, be.const(w, 0), be.shl(x.t, s, w), w))
            if op == "shrl":
                return Bits(w, be.ite(ge, be.const(w, 0), be.lshr(x.t, s, w), w))
            sign = be.extract(x.t, w - 1, w - 1, w)
            fill = be.ite(sign, be.const(w, -1), be.const(w, 0), w)
            return Bits(w, be.ite(ge, fill, be.ashr(x.t, s, w), w))
        if op == "concat":
            return self.concat(V)
        if op == "bit_slice":
            return self.slice(V[0], int(A["start"]), int(A["width"]))
        if op == "zero_ext":
            return self.zext(V[0], int(A["new_bit_count"]))
        if op == "sign_ext":
            return self.sext(V[0], int(A["new_bit_count"]))
        if op == "dynamic_bit_slice":
            x, start = V[0], V[1]
            W = int(A["width"])
            if W == 0:
                return Bits(0, None)
            ww = max(x.w, W)
            xx = self.zext(x, ww)
            s = self._shift_amt(start, ww)
            ge = self._shift_ge(start, ww)
            sh = be.ite(ge, be.const(ww, 0), be.lshr(xx.t, s, ww), ww)
            return self.slice(Bits(ww, sh), 0, W)
        if op == "bit_slice_update":
            x, start, upd = V[0], V[1], V[2]
            w = x.w
            if w == 0:
                return x
            s = self._shift_amt(start, w)
            ge = self._shift_ge(start, w)
            uw = min(upd.w, w)
            mask = be.const(w, (1 << uw) - 1)
            u = self.zext(self.slice(upd, 0, uw), w) if uw else self.B(w, 0)
            m_sh = be.shl(mask, s, w)
            u_sh = be.shl(u.t, s, w)
            r = be.or_(be.and_(x.t, be.not_(m_sh, w), w), u_sh, w)
            return Bits(w, be.ite(ge, x.t, r, w))
        if op == "sel":
            sel = V[0]
            cases = [env[c] for c in ir.attr_list(n, "cases")]
            res = env[A["default"]] if "default" in A else cases[-1]
            last = len(cases) - 1 if "default" in A else len(cases) - 2
            for i in range(last, -1, -1):
                c = self.eq_const(sel, i)
                if be.as_const(c) == 0:
                    continue
                res = self.ite(c, cases[i], res)
            return res
        if op == "priority_sel":
            sel = V[0]
            cases = [env[c] for c in ir.attr_list(n, "cases")]
            res = env[A["default"]]
            for i in range(len(cases) - 1, -1, -1):
                res = self.ite(self.bit(sel, i), cases[i], res)
            return res
        if op == "one_hot_sel":
            sel = V[0]
            cases = [env[c] for c in ir.attr_list(n, "cases")]
            res = self._zero_like(cases[0])
            for i, c in enumerate(cases):
                res = self.vor(res, self.gate(self.bit(sel, i), c))
            return res
        if op == "one_hot":
            x = V[0]
            w = x.w
            lsb = A.get("lsb_prio", "true") == "true"
            bits = []
            seen = self.zero
            order = range(w) if lsb else range(w - 1, -1, -1)
            res = {}
            for i in order:
                b = self.bit(x, i)
                res[i] = self.b_and(b, self.b_not(seen))
                seen = self.b_or(seen, b)
            parts = [Bits(1, self.b_not(seen))] + [Bits(1, res[i]) for i in range(w - 1, -1, -1)]
            return self.concat(parts)
        if op == "encode":
            x = V[0]
            w = n.type[1]
            if w == 0:
                return Bits(0, None)
            acc = be.const(w, 0)
            for i in range(x.w):
                acc = be.or_(acc, be.ite(self.bit(x, i), be.const(w, i), be.const(w, 0), w), w)
            return Bits(w, acc)
        if op == "decode":
            x = V[0]
            W = int(A["width"])
            parts = [Bits(1, self.eq_const(x, i)) for i in range(W - 1, -1, -1)]
            return self.concat(parts)
        if op == "reverse":
            x = V[0]
            return self.concat([Bits(1, self.bit(x, i)) for i in range(x.w)])
        if op in ("and_reduce", "or_reduce", "xor_reduce"):
            x = V[0]
            if x.w == 0:
                return Bits(1, self.one if op == "and_reduce" else self.zero)
            if op == "and_reduce":
                return Bits(1, be.eq(x.t, be.const(x.w, -1), x.w))
            if op == "or_reduce":
                return Bits(1, self.nonzero(x))
            acc = self.bit(x, 0)
            for i in range(1, x.w):
                acc = be.xor(acc, self.bit(x, i), 1)
            return Bits(1, acc)
        if op == "gate":
            return self.gate(V[0].t, V[1])
        if op == "tuple":
            return Tup(list(V))
        if op == "tuple_index":
            return V[0].items[int(A["index"])]
        if op == "array":
            return Arr(list(V))
        if op == "array_index":
            idxs = [env[i] for i in ir.attr_list(n, "indices")]
            return self._array_index(V[0], idxs)
        if op == "array_update":
            idxs = [env[i] for i in ir.attr_list(n, "indices")]
            return self._array_update(V[0], V[1], idxs)
        if op == "array_concat":
            items = []
            for v in V:
                items += self._items(v)
            return Arr(items)
        if op == "array_slice":
            arr, start = V[0], V[1]
            W = int(A["width"])
            ew = start.w + W.bit_length() + 1
            s = self.zext(start, ew)
            out = []
            for j in range(W):
                idx = Bits(ew, be.add(s.t, be.const(ew, j), ew))
                out.append(self._array_index(arr, [idx]))
            return Arr(out)
        if op == "invoke":
            return self._call(A["to_apply"], V, n.name + "/")
        if op == "counted_for":
            trip, stride = int(A["trip_count"]), int(A.get("stride", "1"))
            inv = [env[x] for x in ir.attr_list(n, "invariant_args")] if "invariant_args" in A else []
            f = self.pkg.fns[A["body"]]
            iw = f.params[0][1][1]
            acc = V[0]
            for k in range(trip):
                acc = self._call(A["body"], [self.B(iw, k * stride), acc] + inv, f"{n.name}#{k}/")
            return acc
        if op == "map":
            return Arr([self._call(A["to_apply"], [x], f"{n.name}@{i}/") for i, x in enumerate(self._items(V[0]))])
        if ctx is not None:
            r = ctx.eval_io(n, V, env)
            if r is not None:
                return r
        raise Unsupported(f"操作 {op}")

    def _call(self, fname: str, args: List[Any], sub: str = ""):
        f = self.pkg.fns.get(fname)
        if f is None:
            raise Unsupported(f"调用了不存在的函数 {fname}")
        if fname not in self._fn_order:
            self._fn_order[fname] = ir.topo_order(f.nodes, f.order, [pn for pn, _ in f.params])
        env: Dict[str, Any] = {}
        if len(args) != len(f.params):
            raise Unsupported(f"函数 {fname} 实参个数不对")
        for (pn, _), a in zip(f.params, args):
            env["__param__" + pn] = a
            if pn not in f.nodes:
                env[pn] = a
        saved = self._path
        self._path = path = saved + sub
        hook = self._hook
        for name in self._fn_order[fname]:
            n = f.nodes[name]
            v = self._eval_node(n, env, None)
            if hook is not None:
                v = hook(path + name, n, v)
            env[name] = v
        self._path = saved
        return env[f.ret]

    # ---------- 一次激活
    def step(self, state: Dict[str, Any], inputs: Dict[str, Tuple[Any, Any]], hook=None) -> StepResult:
        """state: 状态元素名 -> 值；inputs: 接收通道名 -> (数据值, valid 1 位或 None)。

        hook 见 __init__ 里的说明；不给就是普通求值。
        """
        proc = self.pkg.proc
        self._asserts = []
        self._hook = hook
        self._path = ""
        ctx = _ProcCtx(self, state, inputs)
        env: Dict[str, Any] = {}
        for name in self._proc_order:
            n = proc.nodes[name]
            v = self._eval_node(n, env, ctx)
            if hook is not None:
                v = hook(name, n, v)
            env[name] = v
        self._hook = None
        next_state = {}
        for se in proc.state:
            cur = state[se.name]
            for pred, val in ctx.nexts.get(se.name, []):
                cur = self.ite(pred, val, cur)
            next_state[se.name] = cur
        sends = {}
        for ch in proc.channels.values():
            if ch.direction != "out":
                continue
            fired = self.zero
            data = self.zero_of(ch.type)
            for pred, val in ctx.sends.get(ch.name, []):
                fired = self.b_or(fired, pred)
                data = self.ite(pred, val, data)
            sends[ch.name] = (fired, self.gate(fired, data))
        recvs = {}
        for ch in proc.channels.values():
            if ch.direction != "in":
                continue
            f = self.zero
            for c in ctx.recvs.get(ch.name, []):
                f = self.b_or(f, c)
            recvs[ch.name] = f
        ok = self.one
        for a in self._asserts:
            ok = self.b_and(ok, a)
        conflicts = {}
        for kind, table in (("send", {k: [p for p, _ in v] for k, v in ctx.sends.items()}),
                            ("recv", ctx.recvs),
                            ("next", {k: [p for p, _ in v] for k, v in ctx.nexts.items()})):
            for key, preds in table.items():
                if len(preds) > 1:
                    conflicts[f"{kind}:{key}"] = self._any_two(preds)
        return StepResult(next_state=next_state, sends=sends, recvs=recvs, assert_ok=ok,
                          n_asserts=len(self._asserts), notes=ctx.notes, conflicts=conflicts)

    def _any_two(self, preds):
        """这些 1 位里是否至少有两个同时为 1。"""
        seen, conf = self.zero, self.zero
        for p in preds:
            conf = self.b_or(conf, self.b_and(seen, p))
            seen = self.b_or(seen, p)
        return conf

    def init_state(self) -> Dict[str, Any]:
        return {se.name: self.lit(se.type, se.init) for se in self.pkg.proc.state}


class _ProcCtx:
    def __init__(self, ev: Evaluator, state, inputs):
        self.ev = ev
        self.state = state
        self.inputs = inputs
        self.sends: Dict[str, List[Tuple[Any, Any]]] = {}
        self.recvs: Dict[str, List[Any]] = {}
        self.nexts: Dict[str, List[Tuple[Any, Any]]] = {}
        self.notes: List[str] = []

    def eval_io(self, n: ir.Node, V, env):
        ev = self.ev
        A = n.attrs
        pred = env[A["predicate"]].t if "predicate" in A else ev.one
        if n.op == "state_read":
            v = self.state[A["state_element"]]
            return ev.gate(pred, v) if "predicate" in A else v
        if n.op == "next_value":
            self.nexts.setdefault(A["state_element"], []).append((pred, env[A["value"]]))
            return Tup([])
        if n.op == "receive":
            ch = A["channel"]
            data, valid = self.inputs[ch]
            blocking = A.get("blocking", "true") != "false"
            if blocking:
                got = pred
                self.recvs.setdefault(ch, []).append(got)
                return Tup([TOK, ev.gate(got, data)])
            got = ev.b_and(pred, valid if valid is not None else ev.one)
            self.recvs.setdefault(ch, []).append(got)
            return Tup([TOK, ev.gate(got, data), Bits(1, got)])
        if n.op == "send":
            ch = A["channel"]
            self.sends.setdefault(ch, []).append((pred, V[1]))
            return TOK
        return None


def nonblocking_channels(pkg: ir.Package) -> List[str]:
    """哪些接收通道上有非阻塞接收（需要 valid 输入）。"""
    out = []
    for n in pkg.proc.nodes.values():
        if n.op == "receive" and n.attrs.get("blocking", "true") == "false":
            ch = n.attrs["channel"]
            if ch not in out:
                out.append(ch)
    return out
