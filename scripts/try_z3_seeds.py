#!/usr/bin/env python3
"""开发用：同一条待查式子，z3 换随机种子 / 换构造途径各试几次，看用时差多少。
用法: try_z3_seeds.py <配对结果目录(含 cert.json)> <语料配对目录> <条目名，如 lemma:00068> [每次秒数]"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.setrecursionlimit(100000)
import z3  # noqa: E402

from viaproc import check  # noqa: E402

res, pair, name = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
slice_s = float(sys.argv[4]) if len(sys.argv) > 4 else 10.0
cert = json.loads((res / "cert.json").read_text())
obl, _ = check.build_obligations((pair / "raw.ir").read_text(), (pair / "opt.ir").read_text(), cert)
asserts = obl[name]
smt2 = check.to_smt2(asserts)
for seed in range(6):
    t = time.time()
    s = z3.SolverFor("QF_BV")
    s.set("timeout", int(slice_s * 1000))
    s.set("random_seed", seed)
    for a in asserts:
        s.add(a)
    print("api  seed", seed, s.check(), round(time.time() - t, 2), flush=True)
for seed in range(3):
    t = time.time()
    s = z3.SolverFor("QF_BV")
    s.set("timeout", int(slice_s * 1000))
    s.set("random_seed", seed)
    s.from_string(smt2)
    print("text seed", seed, s.check(), round(time.time() - t, 2), flush=True)
for tac in ("simplify,bit-blast,sat", "simplify,solve-eqs,bit-blast,aig,sat"):
    t = time.time()
    tc = z3.TryFor(z3.Then(*tac.split(",")), int(slice_s * 1000)).solver()
    for a in asserts:
        tc.add(a)
    try:
        r = tc.check()
    except z3.Z3Exception as e:
        r = f"exc {e}"
    print("tactic", tac, r, round(time.time() - t, 2), flush=True)
