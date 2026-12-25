#!/usr/bin/env python3
"""语义的边界测试（补 scripts/difftest.py 没测到的部分）。

  python scripts/sem_edge_test.py [临时目录，默认 tmp_sem_edge]

bench/sem/edge.x 是一个专门写的 proc：除以 0、移位量不小于位宽、越界读写数组、有符号乘除和取余、
动态位段、bit_slice_update、xor_reduce、decode/encode、array_slice、array_concat、map 展开成的循环……
结果全部发出去。它用官方 ir_converter_main 转成 IR，再用 opt_main 优化，两份 IR 都测：

1. 具体后端对官方解释器：15 个边界值两两组合成 225 次激活的输入队列，本工具的具体模拟（sim.run_fifo）
   和 eval_proc_main 的每个输出通道的输出序列必须完全一样。
2. 求解器后端（证明和复查真正用的那个，sem.Z3Backend，canon 关和开各一遍）对具体后端：同一个状态、
   同一组输入，求解器后端算出来的式子化简成常数后，每个发送通道发没发和发了什么、每个接收通道收没收、
   断言、下一个状态，都必须和具体后端一样。225 组边界输入加 400 组随机输入，状态也随机。

两项都通过退出码 0。临时目录由脚本建、跑完删掉。
"""
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import z3

sys.setrecursionlimit(100000)
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from viaproc import ir, sim, xls  # noqa: E402
from viaproc.sem import Concrete, Evaluator, Z3Backend, build_from_leaves, leaves, type_leaves  # noqa: E402

XLS_DIR = Path(os.environ.get("XLS_DIR", "xls"))
EDGE = [0, 1, 2, 3, 7, 8, 9, 15, 16, 127, 128, 129, 200, 254, 255]


def build(tmp: Path):
    src = HERE.parent / "bench" / "sem" / "edge.x"
    raw = tmp / "raw.ir"
    opt = tmp / "opt.ir"
    raw.write_text(subprocess.run([str(XLS_DIR / "ir_converter_main"), "--top=Edge", str(src)],
                                  capture_output=True, text=True, check=True).stdout)
    opt.write_text(subprocess.run([str(XLS_DIR / "opt_main"), str(raw)],
                                  capture_output=True, text=True, check=True).stdout)
    return raw, opt


def ins_names(pkg):
    ins = [c.name for c in pkg.proc.channels.values() if c.direction == "in"]
    return next(n for n in ins if n.endswith("xs")), next(n for n in ins if n.endswith("ys"))


def official_case(path: Path) -> bool:
    pkg = ir.parse_package(path.read_text())
    cx, cy = ins_names(pkg)
    xs = [a for a in EDGE for _ in EDGE]
    ys = [b for _ in EDGE for b in EDGE]
    queues = {cx: xs, cy: ys}
    mine, stop = sim.run_fifo(pkg, queues, len(xs))
    theirs, err = xls.eval_proc(str(path), pkg, queues, len(xs))
    if theirs is None:
        print(f"  {path.name}: 官方解释器报错 {err}")
        return False
    n = 0
    for ch, vals in mine.items():
        if theirs.get(ch, []) != vals:
            print(f"  {path.name}: 通道 {ch} 不一样: 本工具 {str(vals)[:160]} 官方 {str(theirs.get(ch))[:160]}")
            return False
        n += len(vals)
    print(f"  {path.name}: {len(xs)} 次激活，{len(mine)} 个输出通道共 {n} 个输出值，和 eval_proc_main 完全一样"
          f"（停下原因: {stop or '无'}）")
    return n > 0


def _num(t):
    if isinstance(t, int):
        return t
    if isinstance(t, bool):
        return int(t)
    t = z3.simplify(t)
    if z3.is_true(t):
        return 1
    if z3.is_false(t):
        return 0
    return t.as_long()


def _flat(v):
    return [_num(b.t) for b in leaves(v)]


def backend_case(path: Path, rng: random.Random, n_random: int) -> bool:
    pkg = ir.parse_package(path.read_text())
    cx, cy = ins_names(pkg)
    chans = pkg.proc.channels
    in_ch = [c for c in chans.values() if c.direction == "in"]
    out_ch = [c for c in chans.values() if c.direction == "out"]
    widths = [(se, [w for _, w in type_leaves(se.type)]) for se in pkg.proc.state]
    cases = [(a, b) for a in EDGE for b in EDGE] + [(rng.randrange(256), rng.randrange(256)) for _ in range(n_random)]
    total = 0
    for canon in (False, True):
        ec = Evaluator(Concrete(), pkg)
        ez = Evaluator(Z3Backend(canon=canon), pkg)
        for a, b in cases:
            leaf_vals = {se.name: [rng.randrange(1 << w) for w in ws] for se, ws in widths}
            sc = {se.name: build_from_leaves(se.type, iter(leaf_vals[se.name])) for se, _ in widths}
            sz = {se.name: build_from_leaves(se.type, iter([z3.BitVecVal(v, w) for v, w in
                                                            zip(leaf_vals[se.name], ws)])) for se, ws in widths}
            data = {cx: a, cy: b}
            rc = ec.step(sc, {c.name: (ec.lit(c.type, data[c.name]), None) for c in in_ch})
            rz = ez.step(sz, {c.name: (ez.lit(c.type, data[c.name]), None) for c in in_ch})
            got_c, got_z = [], []
            for c in out_ch:
                fc, dc = rc.sends[c.name]
                fz, dz = rz.sends[c.name]
                got_c.append((_num(fc), _flat(dc)))
                got_z.append((_num(fz), _flat(dz)))
            got_c.append(sorted((k, _num(v)) for k, v in rc.recvs.items()))
            got_z.append(sorted((k, _num(v)) for k, v in rz.recvs.items()))
            got_c.append(_num(rc.assert_ok))
            got_z.append(_num(rz.assert_ok))
            for se, _ in widths:
                got_c.append(_flat(rc.next_state[se.name]))
                got_z.append(_flat(rz.next_state[se.name]))
            total += 1
            if got_c != got_z:
                print(f"  {path.name} canon={canon} 输入 ({a}, {b}) 不一样:\n    具体 {str(got_c)[:300]}\n    求解器 {str(got_z)[:300]}")
                return False
    print(f"  {path.name}: 求解器后端（canon 关、开）和具体后端在 {total} 组状态和输入上完全一样")
    return True


def main():
    tmp = Path(sys.argv[1] if len(sys.argv) > 1 else "tmp_sem_edge")
    tmp.mkdir(parents=True, exist_ok=True)
    ok = True
    try:
        raw, opt = build(tmp)
        rng = random.Random(20261224)
        for p in (raw, opt):
            ok &= official_case(p)
            ok &= backend_case(p, rng, 400)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
