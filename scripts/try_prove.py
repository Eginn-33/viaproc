#!/usr/bin/env python3
"""开发用：对语料里的配对试跑 prove（可选再跑 check）。

在工作目录里跑；语料目录用环境变量 CORPUS 指定，默认 corpus。
用法: try_prove.py [名字过滤] [mode] [总时间上限秒] [check: 0/1] [lemmas: auto/on/off]
"""
import json
import os
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.setrecursionlimit(100000)

from viaproc import check, ir  # noqa: E402
from viaproc.prove import ProveOptions, prove  # noqa: E402

CORPUS = Path(os.environ.get("CORPUS", "corpus"))
ONLY = sys.argv[1] if len(sys.argv) > 1 else ""
MODE = sys.argv[2] if len(sys.argv) > 2 else "ignore"
BUDGET = float(sys.argv[3]) if len(sys.argv) > 3 else 60.0
CHECK = (sys.argv[4] if len(sys.argv) > 4 else "1") == "1"
LEMMAS = sys.argv[5] if len(sys.argv) > 5 else "auto"


def main():
    index = json.loads((CORPUS / "index.json").read_text())
    tally = {}
    for m in index:
        if m.get("opt_rc") != 0 or m["raw"]["procs"] != 1:
            continue
        if ONLY and ONLY not in m["tag"]:
            continue
        d = CORPUS / m["tag"]
        ta, tb = (d / "raw.ir").read_text(), (d / "opt.ir").read_text()
        t0 = time.time()
        try:
            pa, pb = ir.parse_package(ta), ir.parse_package(tb)
            r = prove(pa, pb, ProveOptions(mode=MODE, budget=BUDGET, lemmas=LEMMAS))
            line = f"{r.verdict:10s} {m['tag'][:46]:46s} {time.time() - t0:6.1f}s"
            st = r.stats
            line += f" 位 {st.get('bits_a')}->{st.get('bits_b')} 轮 {st.get('rounds')} 反例 {st.get('ctis')}"
            line += f" 模拟 {st.get('sim_runs')}组/{st.get('sim_s')}s"
            if "lemma" in st:
                line += f" 对应点 {st.get('lemmas')} {json.dumps(st['lemma'])}"
            if r.verdict == "EQUIVALENT":
                c = r.cert
                line += f" map {len(c['map'])} side {len(c['side'])} conflict_free={c['conflict_free']}"
                if CHECK:
                    t1 = time.time()
                    ck = check.check_certificate(ta, tb, c, timeout_s=120)
                    line += f" | check ok={ck['ok']} cf={ck['conflict_free']} {time.time() - t1:.1f}s"
                    lm = ck["lemmas"]
                    if lm["count"]:
                        line += f" lemma复查 {lm['all']}/{lm['count']} z3 {lm['z3_s']}s bzla {lm['bitwuzla_s']}s"
                    if not ck["ok"]:
                        line += " " + json.dumps(ck["obligations"])
                        r.verdict = "CHECK_FAIL"
            else:
                line += " | " + r.reason[:110]
            verdict = r.verdict
        except ir.Unsupported as e:
            verdict, line = "UNSUPPORTED", f"UNSUPPORTED {m['tag'][:46]:46s} {e}"
        except Exception as e:  # noqa
            verdict = "ERROR"
            line = f"ERROR      {m['tag'][:46]:46s} {type(e).__name__}: {str(e)[:120]} | " + \
                traceback.format_exc().strip().splitlines()[-3].strip()[:140]
        tally[verdict] = tally.get(verdict, 0) + 1
        print(line, flush=True)
    print("\n汇总:", tally)


if __name__ == "__main__":
    main()
