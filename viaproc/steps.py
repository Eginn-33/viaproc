"""逐优化步验证：把"优化前 → 优化后"拆成优化器实际走过的一串小步，每一步单独证明、单独出证书。

做法：让官方优化器 opt_main 把每一遍优化之后的 IR 都另存一份（--ir_dump_path），按先后排好，
内容和前一份相同的丢掉，剩下的相邻两份就是"一步"。每一步都是普通的一对 IR，走和 prove 命令
完全相同的流程（找差异 → 无界证明 → 证书独立复查），证书也是普通证书。

为什么有用：
  - 某一步两边不一样时，能直接指出是哪一遍优化改坏的；
  - 整题直接证不出来的时候，拆开的每一小步常常证得出来。

整条链的结论靠"等价可以传下去"：ignore 和 strict 两种比较方式下，每次激活的观测是输入序列的函数，
A 和 B 处处相同、B 和 C 处处相同，则 A 和 C 处处相同。assume 方式（只比两边断言都成立的执行）
不具备这个性质，所以这里不提供。

中间某一份 IR 本工具读不了（用到了不支持的写法）时，跳过它，把前后两步并成一步来证。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import check as check_mod
from .run import Options, analyze
from .xls import XLS_DIR

FORMAT = "viaproc-steps/1"
_NAME = re.compile(r"^(?P<pkg>.+)\.(?P<seq>\d+)\.(?P<what>start|after_.+)$")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def parse_dump_name(name: str) -> Optional[Tuple[int, int, str, str]]:
    """导出文件名 -> (序号, 0 表示起点/1 表示某遍之后, 这一遍的名字, 它属于哪一组)。认不出来返回 None。

    文件名的样子：<包名>.<序号>.after_<这一遍>.<所属的组>.<changed|unchanged>.ir，
    起点是 <包名>.<序号>.start.<所属的组>.<...>.ir。
    """
    if not name.endswith(".ir"):
        return None
    parts = name[:-3].rsplit(".", 2)
    if len(parts) != 3 or parts[2] not in ("changed", "unchanged"):
        return None
    m = _NAME.match(parts[0])
    if not m:
        return None
    what = m.group("what")
    if what == "start":
        return int(m.group("seq")), 0, "start", parts[1]
    return int(m.group("seq")), 1, what[len("after_"):], parts[1]


def dump_passes(raw_path: str, dump_dir: Path, timeout: float = 600.0) -> str:
    """跑官方优化器并把每一遍之后的 IR 存到 dump_dir。返回最终优化结果的文本。"""
    dump_dir.mkdir(parents=True, exist_ok=True)
    cmd = [os.path.join(XLS_DIR, "opt_main"), f"--ir_dump_path={dump_dir}", str(raw_path)]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"opt_main 失败（退出码 {p.returncode}）: {p.stderr.strip()[:300]}")
    return p.stdout


def build_chain(raw_text: str, dump_dir: Path, final_text: str) -> Tuple[List[dict], int]:
    """把导出的文件排成一条链，丢掉和前一份内容相同的。返回 (链, 导出文件总数)。

    链的每一项：{"text", "sha256", "pass", "group", "seq"}；第 0 项是输入本身。
    """
    files = []
    for name in os.listdir(dump_dir):
        info = parse_dump_name(name)
        if info is not None:
            files.append((info[0], info[1], name, info[2], info[3]))
    files.sort()
    chain = [{"text": raw_text, "sha256": _sha(raw_text), "pass": "input", "group": "", "seq": -1}]
    for seq, _k, name, pname, group in files:
        text = (dump_dir / name).read_text()
        sha = _sha(text)
        if sha == chain[-1]["sha256"]:
            continue
        chain.append({"text": text, "sha256": sha, "pass": pname, "group": group, "seq": seq})
    if _sha(final_text) != chain[-1]["sha256"]:
        chain.append({"text": final_text, "sha256": _sha(final_text), "pass": "output", "group": "", "seq": -1})
    return chain, len(files)


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", s)[:48].strip("_") or "x"


def run_steps(raw_path: str, out_dir: str, opt: Options, total_budget: float = 3600.0,
              expect_path: Optional[str] = None, keep_dump: bool = False,
              opt_timeout: float = 600.0, progress=None) -> Dict[str, Any]:
    """对一份优化前的 IR 做逐优化步验证。结果写进 out_dir：
      ir/NNN.<这一遍>.ir     链上每一份不同的 IR（000 是输入）
      steps/NNN/             第 NNN 步（链上第 NNN-1 份 → 第 NNN 份）的 result.json、cert.json 或 cex.json
      steps.json             汇总
    返回汇总 dict，verdict 为：
      EQUIVALENT      每一步都证出等价且证书通过复查；
      DIFFERENT_STEP  有一步找到了经确认的差异（"bad_steps" 里列出是哪几遍优化）；
      UNKNOWN         其余情况。
    """
    if opt.mode == "assume":
        raise ValueError("逐优化步验证不支持 assume 方式（等价传不下去），请用 ignore 或 strict")
    t0 = time.time()
    out = Path(out_dir)
    (out / "ir").mkdir(parents=True, exist_ok=True)
    (out / "steps").mkdir(parents=True, exist_ok=True)
    raw_text = Path(raw_path).read_text()
    dump_dir = out / "dump"
    try:
        final_text = dump_passes(raw_path, dump_dir, opt_timeout)
        chain, n_dumps = build_chain(raw_text, dump_dir, final_text)
    finally:
        if not keep_dump:
            shutil.rmtree(dump_dir, ignore_errors=True)
    for i, c in enumerate(chain):
        c["file"] = f"ir/{i:03d}.{_safe(c['pass'])}.ir"
        (out / c["file"]).write_text(c["text"])
    summary: Dict[str, Any] = {
        "format": FORMAT, "input": str(raw_path), "mode": opt.mode, "obs_recv": opt.obs_recv,
        "dump_files": n_dumps, "distinct": len(chain),
        "chain": [{k: c[k] for k in ("file", "sha256", "pass", "group", "seq")} for c in chain],
        "final_sha256": _sha(final_text), "steps": [], "skipped": [],
    }
    if expect_path:
        summary["expect"] = str(expect_path)
        summary["expect_matches"] = _sha(Path(expect_path).read_text()) == summary["final_sha256"]

    steps: List[dict] = summary["steps"]
    prev = 0
    for cur in range(1, len(chain)):
        left = total_budget - (time.time() - t0)
        rec: Dict[str, Any] = {"index": len(steps) + 1, "from": prev, "to": cur,
                               "pass": chain[cur]["pass"], "group": chain[cur]["group"],
                               "passes": [chain[k]["pass"] for k in range(prev + 1, cur + 1)]}
        if left <= 0:
            rec.update(verdict="UNKNOWN", reason="总时间用完")
            steps.append(rec)
            prev = cur
            continue
        res = analyze(str(out / chain[prev]["file"]), str(out / chain[cur]["file"]), opt)
        if res["verdict"] in ("UNSUPPORTED", "ERROR") and cur < len(chain) - 1:
            # 这一份中间 IR 读不了：跳过它，下一轮从同一个起点直接证到再下一份
            summary["skipped"].append({"index": cur, "pass": chain[cur]["pass"], "reason": res.get("reason", "")[:200]})
            continue
        d = out / "steps" / f"{rec['index']:03d}"
        d.mkdir(parents=True, exist_ok=True)
        slim = {k: v for k, v in res.items() if k not in ("cert", "cex")}
        (d / "result.json").write_text(json.dumps(slim, indent=1, ensure_ascii=False))
        if res.get("cert"):
            (d / "cert.json").write_text(json.dumps(res["cert"]))
        if res.get("cex"):
            (d / "cex.json").write_text(json.dumps(res["cex"], indent=1, ensure_ascii=False))
        rec.update(verdict=res["verdict"], check_level=res.get("check_level"),
                   conflict_free=res.get("conflict_free"), found_by=res.get("found_by"),
                   confirmed_official=res.get("confirmed_official"), reason=res.get("reason"),
                   secs=res["times"].get("total"), dir=f"steps/{rec['index']:03d}")
        steps.append(rec)
        if progress:
            progress(rec)
        prev = cur

    bad = [s for s in steps if s["verdict"] == "DIFFERENT"]
    unknown = [s for s in steps if s["verdict"] not in ("EQUIVALENT", "DIFFERENT")]
    levels = [s.get("check_level") for s in steps if s["verdict"] == "EQUIVALENT"]
    if bad:
        verdict = "DIFFERENT_STEP"
    elif unknown or not all(lv in ("all", "some") for lv in levels):
        verdict = "UNKNOWN"
    else:
        verdict = "EQUIVALENT"
    summary.update(
        verdict=verdict,
        check_level=("all" if all(lv == "all" for lv in levels) else "some") if verdict == "EQUIVALENT" else None,
        conflict_free=all(s.get("conflict_free") is True for s in steps) if verdict == "EQUIVALENT" else None,
        counts={"steps": len(steps), "equivalent": len(levels), "different": len(bad), "unknown": len(unknown),
                "skipped_intermediates": len(summary["skipped"])},
        bad_steps=[{"index": s["index"], "passes": s["passes"]} for s in bad],
        unknown_steps=[{"index": s["index"], "passes": s["passes"], "reason": s.get("reason")} for s in unknown],
        total_s=round(time.time() - t0, 2))
    (out / "steps.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    return summary


def check_chain(out_dir: str, timeout_s: float = 300.0, solvers=("z3", "bitwuzla"),
                raw_path: Optional[str] = None, opt_path: Optional[str] = None) -> Dict[str, Any]:
    """独立复查一条链（run_steps 的输出目录）。不调用证明搜索，只用证书复查器。

    查四件事：每份 IR 文件的内容和 steps.json 里记的指纹一致；各步首尾相接、从第 0 份（输入）
    一直连到最后一份；每一步的证书对的就是这一步的两份 IR；每张证书都通过复查。
    给了 raw_path / opt_path 时，再核对链的第一份 / 最后一份就是这两个文件（内容逐字相同）——
    这样结论说的才是"你手里这两份 IR 等价"，而不只是"目录里自称的首尾两份等价"。
    """
    out = Path(out_dir)
    summary = json.loads((out / "steps.json").read_text())
    if summary.get("format") != FORMAT:
        return {"ok": False, "reason": f"steps.json 格式不认识: {summary.get('format')!r}"}
    if summary.get("mode") == "assume":
        return {"ok": False, "reason": "assume 方式下等价传不下去"}
    chain = summary["chain"]
    texts = []
    for c in chain:
        text = (out / c["file"]).read_text()
        if _sha(text) != c["sha256"]:
            return {"ok": False, "reason": f"{c['file']} 的内容和记录的指纹对不上"}
        texts.append(text)
    if chain[-1]["sha256"] != summary["final_sha256"]:
        return {"ok": False, "reason": "链的最后一份不是优化器的最终输出"}
    if raw_path is not None and _sha(Path(raw_path).read_text()) != chain[0]["sha256"]:
        return {"ok": False, "reason": "链的第一份和给的优化前 IR 不是同一个文件"}
    if opt_path is not None and _sha(Path(opt_path).read_text()) != chain[-1]["sha256"]:
        return {"ok": False, "reason": "链的最后一份和给的优化后 IR 不是同一个文件"}
    at = 0
    results = []
    for s in summary["steps"]:
        if s["from"] != at:
            return {"ok": False, "reason": f"第 {s['index']} 步没有接在上一步后面"}
        at = s["to"]
        cert_path = out / s.get("dir", "") / "cert.json"
        if s.get("verdict") != "EQUIVALENT" or not cert_path.exists():
            return {"ok": False, "reason": f"第 {s['index']} 步没有证书（结论 {s.get('verdict')}）"}
        cert = json.loads(cert_path.read_text())
        if cert.get("mode") != summary["mode"] or bool(cert.get("obs_recv", True)) != bool(summary["obs_recv"]):
            return {"ok": False, "reason": f"第 {s['index']} 步证书的比较方式和整条链不一致"}
        try:
            ck = check_mod.check_certificate(texts[s["from"]], texts[s["to"]], cert, solvers=solvers,
                                             timeout_s=timeout_s)
        except check_mod.CertError as e:
            return {"ok": False, "reason": f"第 {s['index']} 步证书不合法: {e}"}
        results.append({"index": s["index"], "level": ck["level"], "conflict_free": ck["conflict_free"]})
        if not ck["ok_any"]:
            return {"ok": False, "reason": f"第 {s['index']} 步证书没通过复查", "steps": results}
    if at != len(chain) - 1:
        return {"ok": False, "reason": "各步没有连到最后一份 IR"}
    return {"ok": True, "level": "all" if all(r["level"] == "all" for r in results) else "some",
            "conflict_free": all(r["conflict_free"] for r in results), "steps": results}
