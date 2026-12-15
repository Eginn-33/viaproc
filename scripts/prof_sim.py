#!/usr/bin/env python3
"""开发用：看具体模拟慢在哪。用法: prof_sim.py <配对目录> [步数]"""
import cProfile
import pstats
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.setrecursionlimit(100000)
from viaproc import ir  # noqa: E402
from viaproc.sim import JointSim  # noqa: E402

d = Path(sys.argv[1])
steps = int(sys.argv[2]) if len(sys.argv) > 2 else 6
pa, pb = ir.parse_package((d / "raw.ir").read_text()), ir.parse_package((d / "opt.ir").read_text())
js = JointSim(pa, pb)
rng = random.Random(1)
js.reset()
t = time.time()
pr = cProfile.Profile()
pr.enable()
for _ in range(steps):
    js.step(js.random_inputs(rng))
pr.disable()
print(f"{steps} 步 {time.time() - t:.2f}s")
pstats.Stats(pr).sort_stats("cumulative").print_stats(28)
