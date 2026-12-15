#!/usr/bin/env python3
"""把 hunt / mutants 的原始记录汇成一份 summary.md 和 summary.json。

用法:
  python scripts/make_tables.py <输出目录> <名字=结果目录> [<名字=结果目录> ...]
例:
  python scripts/make_tables.py data/ examples=results split=results_split

只读 pairs*.jsonl 和 mutants*.jsonl，表里每个数都是从这些记录里数出来的，不做任何估算。
"""
import json
import statistics
import sys
from collections import Counter
from pathlib import Path


def load(d: Path, stem: str):
    recs = []
    for p in sorted(d.glob(f"{stem}*.jsonl")):
        for line in p.read_text().splitlines():
            if line.strip():
                recs.append(json.loads(line))
    return recs


def fmt_s(x):
    return "-" if x is None else (f"{x:.2f}" if x < 100 else f"{x:.0f}")


def med(xs):
    return round(statistics.median(xs), 2) if xs else None


def official_brief(off):
    """官方有限步检查：最深做到第几步、结论、总用时。"""
    if not off:
        return None, None, None
    okn = [o["n"] for o in off if o["result"] == "equivalent"]
    last = off[-1]
    total = round(sum(o["secs"] for o in off), 2)
    return (max(okn) if okn else 0), last["result"] + f"@{last['n']}", total


def pairs_section(name, recs, out_lines, summary):
    by_mode = {}
    for r in recs:
        by_mode.setdefault(r["mode"], []).append(r)
    summary[name] = {}
    for mode, rs in by_mode.items():
        rs.sort(key=lambda r: r["tag"])
        scope = [r for r in rs if r["verdict"] != "UNSUPPORTED"]
        c = Counter(r["verdict"] for r in rs)
        eq = [r for r in scope if r["verdict"] == "EQUIVALENT"]
        lv = Counter(r.get("check_level") for r in eq)
        cf_bad = [r["tag"] for r in eq if r.get("conflict_free") is not True]
        prove_t = [r["times"].get("prove") for r in eq if r["times"].get("prove") is not None]
        check_t = [r["times"].get("check") for r in eq if r["times"].get("check") is not None]
        s = {
            "pairs_total": len(rs), "in_scope": len(scope), "verdicts": dict(c),
            "equivalent_check_level": {str(k): v for k, v in lv.items()},
            "equivalent_but_conflict_free_unproved": cf_bad,
            "prove_s_median": med(prove_t), "prove_s_max": max(prove_t) if prove_t else None,
            "check_s_median": med(check_t), "check_s_max": max(check_t) if check_t else None,
        }
        # 官方有限步对照
        off_rows = [r for r in scope if r.get("official")]
        if off_rows:
            full = sum(1 for r in off_rows if all(o["result"] == "equivalent" for o in r["official"])
                       and r["official"][-1]["n"] >= 64)
            s["official"] = {
                "pairs_with_official_run": len(off_rows),
                "equivalent_up_to_64": full,
                "stopped_early": len(off_rows) - full,
                "last_results": dict(Counter(r["official"][-1]["result"].split(":")[0] for r in off_rows)),
            }
        summary[name][mode] = s

        out_lines.append(f"\n## {name} / 断言模式 {mode}\n")
        out_lines.append(f"- 配对总数 {len(rs)}，范围内 {len(scope)}，结论分布 {dict(c)}")
        out_lines.append(f"- 判等价的 {len(eq)} 对里，证书复查级别 {dict(lv)}（all = 两个求解器都确认；some = 一个确认另一个超时）")
        if cf_bad:
            out_lines.append(f"- 判等价但没能证出'同一通道一次激活不会多次收发'的 {len(cf_bad)} 对: {', '.join(cf_bad)}")
        out_lines.append(f"- 证明用时 中位数 {fmt_s(s['prove_s_median'])}s 最大 {fmt_s(s['prove_s_max'])}s；"
                         f"复查用时 中位数 {fmt_s(s['check_s_median'])}s 最大 {fmt_s(s['check_s_max'])}s")
        if off_rows:
            o = s["official"]
            out_lines.append(f"- 官方有限步检查跑了 {o['pairs_with_official_run']} 对：一路做到 64 步都报等价的 {o['equivalent_up_to_64']} 对，"
                             f"中途停下的 {o['stopped_early']} 对（最后一次结果 {o['last_results']}）")
        out_lines.append("")
        out_lines.append("| 配对 | 结论 | 复查 | 状态位 A→B | 轮 | 反例 | 映射/约束/对应点 | 证明 s | 复查 s | 官方最深等价步数 | 官方最后结果 | 官方总用时 s | 说明 |")
        out_lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in scope:
            st = r.get("prove_stats", {})
            cs = r.get("cert_size", {})
            on, olast, ot = official_brief(r.get("official"))
            note = (r.get("reason") or "")[:70].replace("|", "/")
            if r["verdict"] == "DIFFERENT":
                cb = r.get("cex_brief", {})
                note = f"第 {cb.get('step')} 次激活 {cb.get('what')}；官方重放确认={r.get('confirmed_official')} " + note
            out_lines.append(
                f"| {r['tag']} | {r['verdict']} | {r.get('check_level') or '-'} | {st.get('bits_a', '-')}→{st.get('bits_b', '-')} "
                f"| {st.get('rounds', '-')} | {st.get('ctis', '-')} "
                f"| {cs.get('map', '-')}/{cs.get('side', '-')}/{cs.get('lemmas', '-')} "
                f"| {fmt_s(r['times'].get('prove'))} | {fmt_s(r['times'].get('check'))} "
                f"| {on if on is not None else '-'} | {olast or '-'} | {fmt_s(ot)} | {note} |")
        uns = [r for r in rs if r["verdict"] == "UNSUPPORTED"]
        if uns:
            why = Counter((r.get("reason") or "")[:60] for r in uns)
            out_lines.append(f"\n范围外 {len(uns)} 对，原因分布：")
            for k, v in why.most_common():
                out_lines.append(f"- {v} 对：{k}")


def mutants_section(name, recs, out_lines, summary):
    if not recs:
        return
    valid = [r for r in recs if r["verdict"] != "INVALID_MUTANT"]
    c = Counter(r["verdict"] for r in recs)
    by_kind = {}
    for r in valid:
        by_kind.setdefault(r["kind"], Counter())[r["verdict"]] += 1
    diff = [r for r in valid if r["verdict"] == "DIFFERENT"]
    conf = Counter(str(r.get("confirmed_official")) for r in diff)
    found_by = Counter(r.get("found_by") for r in diff)
    # 官方有限步检查在它跑过的步数内有没有看出来
    off_missed = [r for r in diff if r.get("official") and all(o["result"] == "equivalent" for o in r["official"])]
    off_caught = [r for r in diff if r.get("official") and any(o["result"] == "different" for o in r["official"])]
    eq = [r for r in valid if r["verdict"] == "EQUIVALENT"]
    eq_lv = Counter(r.get("check_level") for r in eq)
    # 官方说不同而本工具说等价 = 本工具漏报，必须为 0
    contradiction = [f"{r['tag']}/m{r['mutant']:02d}" for r in eq
                     if any(o["result"] == "different" for o in r.get("official", []))]
    s = {"total": len(recs), "valid": len(valid), "verdicts": dict(c),
         "by_kind": {k: dict(v) for k, v in by_kind.items()},
         "different_confirmed_official": dict(conf), "different_found_by": dict(found_by),
         "different_official_bounded_missed": len(off_missed), "different_official_bounded_caught": len(off_caught),
         "equivalent_check_level": {str(k): v for k, v in eq_lv.items()},
         "official_different_but_we_equivalent": contradiction}
    summary[name + ":mutants"] = s
    out_lines.append(f"\n## {name} / 人为改坏的负例\n")
    out_lines.append(f"- 共造 {len(recs)} 个，官方工具认可（能正常解析）的 {len(valid)} 个；结论分布 {dict(c)}")
    out_lines.append(f"- 判不等价的 {len(diff)} 个：来源 {dict(found_by)}；官方解释器重放确认情况 {dict(conf)}")
    out_lines.append(f"- 这 {len(diff)} 个里，官方有限步检查在所跑步数内也报不同的 {len(off_caught)} 个，全报等价（没看出来）的 {len(off_missed)} 个")
    out_lines.append(f"- 判等价的 {len(eq)} 个（改动对外不可见），证书复查级别 {dict(eq_lv)}")
    out_lines.append(f"- 官方报不同而本工具判等价（漏报）的：{len(contradiction)} 个 {contradiction if contradiction else ''}")
    out_lines.append("")
    out_lines.append("| 改法 | " + " | ".join(sorted({v for k in by_kind.values() for v in k})) + " |")
    cols = sorted({v for k in by_kind.values() for v in k})
    out_lines.append("|---|" + "---|" * len(cols))
    for k, v in sorted(by_kind.items()):
        out_lines.append(f"| {k} | " + " | ".join(str(v.get(x, 0)) for x in cols) + " |")
    if off_missed:
        out_lines.append("\n官方有限步检查没看出来、本工具查出来的负例：\n")
        out_lines.append("| 配对 | 编号 | 改法 | 第几次激活才不同 | 官方跑到第几步 | 官方重放确认 |")
        out_lines.append("|---|---|---|---|---|---|")
        for r in off_missed:
            out_lines.append(f"| {r['tag']} | m{r['mutant']:02d} | {r['desc'][:50].replace('|', '/')} "
                             f"| {r.get('cex_brief', {}).get('step')} | {r['official'][-1]['n']} | {r.get('confirmed_official')} |")


def main():
    out_dir = Path(sys.argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = ["# viaproc 实验汇总", "",
             "本文件由 `scripts/make_tables.py` 从原始运行记录（`pairs*.jsonl`、`mutants*.jsonl`）自动生成，没有手填的数。", ""]
    summary = {}
    for spec in sys.argv[2:]:
        name, d = spec.split("=", 1)
        d = Path(d)
        pairs_section(name, load(d, "pairs"), lines, summary)
        mutants_section(name, load(d, "mutants"), lines, summary)
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
