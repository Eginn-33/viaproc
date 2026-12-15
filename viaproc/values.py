"""具体数值的小工具：随机生成、和 XLS 文本格式互转。

约定：bits -> int；tuple/array -> list；token -> None。
"""
from __future__ import annotations

import random
from typing import Any, List

from . import ir
from .ir import split_top
from .sem import Arr, Bits, Evaluator, Tok, Tup, TOK


def random_bits(w: int, rng: random.Random) -> int:
    if w == 0:
        return 0
    r = rng.random()
    if r < 0.15:
        return 0
    if r < 0.25:
        return (1 << w) - 1
    if r < 0.45:
        return rng.randrange(0, min(1 << w, 4))
    if r < 0.55:
        return 1 << rng.randrange(w)
    if r < 0.75:
        # 有效位数随机：小数、中等大小的数都有机会出现（地址、计数这类输入需要）
        return rng.getrandbits(rng.randrange(1, w + 1))
    return rng.getrandbits(w)


def random_value(t: ir.Type, rng: random.Random) -> Any:
    k = t[0]
    if k == "bits":
        return random_bits(t[1], rng)
    if k == "token":
        return None
    if k == "tuple":
        return [random_value(x, rng) for x in t[1]]
    return [random_value(t[1], rng) for _ in range(t[2])]


def to_xls_text(t: ir.Type, v: Any) -> str:
    k = t[0]
    if k == "bits":
        return f"bits[{t[1]}]:{hex(v)}"
    if k == "token":
        return "token"
    if k == "tuple":
        return "(" + ", ".join(to_xls_text(tt, vv) for tt, vv in zip(t[1], v)) + ")"
    return "[" + ", ".join(to_xls_text(t[1], vv) for vv in v) + "]"


def parse_xls_text(s: str) -> Any:
    """解析带类型前缀的 XLS 值文本，如 (bits[8]:0x1, [bits[1]:0x0])。"""
    s = s.strip()
    if s.startswith("(") and s.endswith(")"):
        inner = s[1:-1].strip()
        return [parse_xls_text(p) for p in split_top(inner)] if inner else []
    if s.startswith("[") and s.endswith("]"):
        return [parse_xls_text(p) for p in split_top(s[1:-1])]
    if s == "token":
        return None
    if ":" in s:
        s = s.rsplit(":", 1)[1]
    return int(s.replace("_", ""), 0)


def val_to_py(v) -> Any:
    if isinstance(v, Bits):
        return v.t if v.w else 0
    if isinstance(v, Tok):
        return None
    return [val_to_py(x) for x in v.items]


def py_to_val(ev: Evaluator, t: ir.Type, v: Any):
    return ev.lit(t, v)


def strip_tokens(t: ir.Type, v: Any) -> Any:
    """比较用：去掉 token 位置。"""
    k = t[0]
    if k == "bits":
        return v
    if k == "token":
        return None
    if k == "tuple":
        return [strip_tokens(tt, vv) for tt, vv in zip(t[1], v)]
    return [strip_tokens(t[1], vv) for vv in v]
