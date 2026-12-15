#!/usr/bin/env python3
"""开发用：打印某个配对结果里复查的明细和证明统计。用法: show_check.py <result.json> [...]"""
import json
import sys

for p in sys.argv[1:]:
    r = json.load(open(p))
    print("==", p.split("/pairs/")[-1], r["verdict"], r.get("check_level"), r.get("reason", ""))
    print("  times", r.get("times"), "size", r.get("size"))
    st = dict(r.get("prove_stats", {}))
    st.pop("solver_calls", None)
    print("  prove", json.dumps(st, ensure_ascii=False)[:700])
    ck = r.get("check")
    if ck:
        print("  obligations", json.dumps(ck.get("obligations"), ensure_ascii=False)[:600])
        lm = dict(ck.get("lemmas", {}))
        na = lm.pop("not_all", {})
        print("  lemmas", lm, "没被两个求解器都确认的:", json.dumps(na, ensure_ascii=False)[:400])
    if r.get("bmc"):
        print("  bmc", r["bmc"])
    if r.get("replay"):
        print("  replay", json.dumps(r["replay"], ensure_ascii=False)[:600])
