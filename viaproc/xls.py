"""调用 XLS 官方程序（解释器、有限步等价检查）。"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

from . import ir
from .values import parse_xls_text, to_xls_text

XLS_DIR = os.environ.get("XLS_DIR", "xls")


def _run(cmd: List[str], timeout: float) -> Tuple[int, str, str, float]:
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr, time.time() - t0
    except subprocess.TimeoutExpired:
        return -9, "", "TIMEOUT", time.time() - t0


def eval_proc(ir_path: str, pkg: ir.Package, queues: Dict[str, List[Any]], ticks: int,
              timeout: float = 120.0) -> Tuple[Optional[Dict[str, List[Any]]], str]:
    """用官方 IR 解释器跑 ticks 次。queues: 接收通道 -> 值列表。

    返回 ({发送通道: [值...]}, 错误信息)。出错时第一个为 None。
    """
    chans = pkg.proc.channels
    lines = []
    for name, vals in queues.items():
        lines.append(f"{name} : {{")
        for v in vals:
            lines.append("  " + to_xls_text(chans[name].type, v))
        lines.append("}")
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write("\n".join(lines) + "\n")
        in_path = f.name
    try:
        cmd = [os.path.join(XLS_DIR, "eval_proc_main"), ir_path, "--backend=ir_interpreter",
               f"--ticks={ticks}"]
        if queues:
            cmd.append(f"--inputs_for_all_channels={in_path}")
        rc, so, se, _ = _run(cmd, timeout)
    finally:
        os.unlink(in_path)
    text = so + "\n" + se
    if "Error:" in text or rc != 0:
        m = re.search(r"Error:.*", text)
        return None, (m.group(0) if m else f"rc={rc}")[:300]
    out: Dict[str, List[Any]] = {c.name: [] for c in chans.values() if c.direction == "out"}
    cur = None
    for line in so.splitlines():
        s = line.strip()
        m = re.match(r"^([\w.]+)\s*:\s*\{$", s)
        if m:
            cur = m.group(1)
            out.setdefault(cur, [])
            continue
        if s == "}":
            cur = None
            continue
        if cur is not None and s:
            out[cur].append(parse_xls_text(s))
    return out, ""


def official_bounded_check(a_path: str, b_path: str, n: int, timeout: float = 120.0,
                           solver: str = "z3") -> Tuple[str, float]:
    """官方有限步检查。返回 (结论, 秒)。结论: equivalent / different / timeout / error:..."""
    cmd = [os.path.join(XLS_DIR, "check_ir_equivalence_main"), a_path, b_path,
           f"--activation_count={n}", f"--solver={solver}"]
    rc, so, se, dt = _run(cmd, timeout)
    text = so + se
    if rc == -9:
        return "timeout", dt
    if "Verified equivalent" in text:
        return "equivalent", dt
    if "Verified NOT equivalent" in text or "not equivalent" in text.lower():
        return "different", dt
    last = [l for l in text.strip().splitlines() if l.strip()]
    return "error:" + (last[0][:160] if last else f"rc={rc}"), dt
