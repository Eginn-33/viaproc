#!/usr/bin/env python3
"""抽几条逐优化步的链重新生成、独立复查，再和跑表留下的汇总记录对照。

整理包里不带链本身（每条链的中间 IR 和每一步的证书），只带每条链的汇总记录 steps*.jsonl。
这个脚本对给定的每个设计：
  1. 用 `viaproc steps` 重新生成整条链（官方优化器现跑一遍，每一步现证、现出证书）；
  2. 用 `viaproc check-steps` 独立复查整条链，并核对链的两头就是语料里的 raw.ir 和 opt.ir；
  3. 把步数、不同的 IR 份数、每一步是优化器的哪几遍、每一步的结论和复查级别、是否每一步都证出不会多次收发，
     同汇总记录里的逐项对照。

在工作目录里跑（目录下有语料目录和 results/）:
  python scripts/rebuild_chains.py <输出目录> <语料名>:<配对名> [...]
重新生成的链留在 <输出目录>/<配对名>/。
退出码 0 = 每一条都重新证出、整链复查通过且两个求解器都确认、每一步都证出不会多次收发，并且和记录一致。
"""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

PY = sys.executable


def cli(*args, timeout=7200):
    t0 = time.time()
    p = subprocess.run([PY, "-m", "viaproc", *args], capture_output=True, text=True, timeout=timeout)
    lines = [ln for ln in p.stdout.strip().splitlines() if ln.strip()] or [""]
    return p.returncode, lines, round(time.time() - t0, 1)


def record(corpus, tag):
    for p in sorted((Path("results") / corpus).glob("steps*.jsonl")):
        for line in p.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                if r["tag"] == tag:
                    return r
    return None


def one(out, corpus, tag):
    pair = Path(corpus) / tag
    raw, optp = pair / "raw.ir", pair / "opt.ir"
    rec = record(corpus, tag)
    if rec is None or not raw.exists():
        print(f"{tag}: 语料或汇总记录里没有这个设计")
        return False
    d = out / tag
    shutil.rmtree(d, ignore_errors=True)
    rc, lines, secs = cli("steps", str(raw), "-o", str(d), "--expect", str(optp), "--step-budget", "60")
    print(f"{tag}: steps 退出码 {rc}，{secs}s | {lines[0][:80]}", flush=True)
    if rc != 0:
        return False
    s = json.loads((d / "steps.json").read_text())
    rc2, lines2, secs2 = cli("check-steps", str(d), "--raw", str(raw), "--opt", str(optp))
    last = lines2[-1][:80]
    print(f"{tag}: check-steps 退出码 {rc2}，{secs2}s | {last}", flush=True)
    checks = {
        "记录里这条链全证出": rec.get("verdict") == "EQUIVALENT",
        "重新生成的链全证出": s["verdict"] == "EQUIVALENT",
        "整链复查通过": rc2 == 0,
        "两个求解器都确认": last.startswith("CERTIFIED") and not last.startswith("CERTIFIED-BY-ONE"),
        "每一步都证出不会多次收发": "（但" not in last and s.get("conflict_free") is True
                        and rec.get("conflict_free") is True,
        "终点是语料里的 opt.ir": s.get("expect_matches") is True,
        "不同的 IR 份数和记录一致": s["distinct"] == rec.get("distinct"),
        "步数和记录一致": len(s["steps"]) == len(rec.get("steps") or []),
        "每一步对应的优化遍和记录一致": [x["passes"] for x in s["steps"]] == [x["passes"] for x in rec.get("steps") or []],
        "每一步的结论和记录一致": [x["verdict"] for x in s["steps"]] == [x["verdict"] for x in rec.get("steps") or []],
        "每一步的复查级别和记录一致": [x.get("check_level") for x in s["steps"]]
                          == [x.get("check_level") for x in rec.get("steps") or []],
    }
    bad = [k for k, v in checks.items() if not v]
    print(f"{tag}: {len(s['steps'])} 步（记录 {len(rec.get('steps') or [])} 步），"
          + ("和记录一致，整链复查通过" if not bad else "没通过: " + "；".join(bad)), flush=True)
    return not bad


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    ok = 0
    items = sys.argv[2:]
    for item in items:
        corpus, _, tag = item.partition(":")
        ok += bool(one(out, corpus, tag))
    print(f"重建并复查的链 {len(items)} 条，通过 {ok} 条")
    sys.exit(0 if ok == len(items) else 1)


if __name__ == "__main__":
    main()
