#!/usr/bin/env bash
# 开发用：看一个批量结果目录的进度（各结论多少、最慢的几对、最近几行日志）。
# 用法: progress.sh <结果目录> [hunt|mutants]
set -u
OUT="${1:?}"; CMD="${2:-hunt}"
STEM=pairs; [ "$CMD" = "mutants" ] && STEM=mutants
cat "$OUT"/$STEM*.jsonl 2>/dev/null | "${PY:-python3}" -c '
import json, sys
from collections import Counter
rs = [json.loads(l) for l in sys.stdin if l.strip()]
c = Counter((r.get("mode", "-"), r["verdict"]) for r in rs)
print("已完成", len(rs), dict(sorted((f"{m}:{v}", n) for (m, v), n in c.items())))
lv = Counter(r.get("check_level") for r in rs if r["verdict"] == "EQUIVALENT")
print("等价的复查级别", dict(lv))
for r in rs:
    if r["verdict"] not in ("EQUIVALENT", "UNSUPPORTED", "INVALID_MUTANT") or (r["verdict"] == "EQUIVALENT" and r.get("check_level") != "all"):
        tag = r["tag"] + ("/m%02d" % r["mutant"] if "mutant" in r else "")
        print(" ", r["verdict"], r.get("check_level"), tag[:70], r.get("times", {}).get("total"), (r.get("reason") or "")[:90], r.get("cex_brief", ""), "官方确认=%s" % r.get("confirmed_official") if r["verdict"] == "DIFFERENT" else "")
slow = sorted((r for r in rs if "times" in r), key=lambda r: -r["times"].get("total", 0))[:6]
print("最慢:", [(r["tag"][:40], r["times"].get("total")) for r in slow])
uns = Counter((r.get("reason") or "")[:70] for r in rs if r["verdict"] in ("UNSUPPORTED", "ERROR"))
for k, v in uns.most_common(12):
    print("  范围外/出错", v, k)
'
tail -q -n 1 "$OUT"/logs/$CMD.shard*.log 2>/dev/null | cut -c1-160
