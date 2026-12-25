#!/usr/bin/env python3
"""第二版（算术关系、多 proc 的包）的结果表：从原始记录生成，写成 Markdown 和 JSON。

  python scripts/v2_tables.py <输出.md> \\
      third=third/third.corpus.jsonl,third/third.corpus_split.jsonl,third/third.corpus_var.jsonl \\
      arith_v1=results_arith_v1 arith=results_arith arith_mut=results_arith \\
      net=results_net/corpus,results_net/corpus_var \\
      net_mut=third/net_mutants2.jsonl net_orig=third/net_originals.jsonl

每一项都是逗号分隔的文件或目录；目录里读 pairs*.jsonl / mutants*.jsonl。缺的项对应的表不出。
T1、T2、T3 依次是论文的表 10、11、12。同一份输出旁边写一份同名 .json，放表里每个数。
net 目录里要有 pairs/<包名>/ignore/net.json（网络证书），按内容去重的 proc 对数从那里数。
"""
import json
import statistics
import sys
from collections import Counter
from pathlib import Path


def load(spec: str, stem: str = "pairs"):
    out = []
    for part in spec.split(","):
        p = Path(part)
        files = sorted(p.glob(f"{stem}*.jsonl")) if p.is_dir() else [p]
        for f in files:
            if f.exists():
                out += [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
    return out


def med(xs):
    return round(statistics.median(xs), 2) if xs else "–"


def mx(xs):
    return round(max(xs), 2) if xs else "–"


def corpus_of(path: str) -> str:
    c = path.split("/")[0]
    if c == "results":
        c = path.split("/")[1]
    return {"corpus": "package", "corpus_split": "proc", "corpus_var": "variant"}.get(c, c)


def table(rows, cols, head):
    lines = ["| " + " | ".join([head] + cols) + " |", "|" + "---|" * (len(cols) + 1)]
    for name, vals in rows:
        lines.append("| " + " | ".join([name] + [str(v) for v in vals]) + " |")
    return "\n".join(lines)


def net_reason(r) -> str:
    """网络没判等价的原因归类（按 net.py 的报错文字）。"""
    why = r.get("reason") or ""
    if "之间没有先后" in why:
        return "unordered"
    return "same_channel" if "上有几个" in why else "other"


def distinct_pairs(eq, dirs):
    """判等价的包里 proc 对按内容（拆出来的两份文本的指纹）去重后有几对；缺网络证书的话返回 "–"。"""
    seen = set()
    for r in eq:
        fs = [f for d in dirs for f in [d / "pairs" / r["tag"] / "ignore" / "net.json"] if f.exists()]
        if len(fs) != 1:
            return "–"
        seen |= {(p["a_sha256"], p["b_sha256"]) for p in json.loads(fs[0].read_text())["pairs"]}
    return len(seen) if eq else 0


def new_format(rs, where):
    if any("stops" not in r.get("official_run", {}) for r in rs):
        sys.exit(f"{where}: 旧格式的记录（没有 stops），官方对比那一步要用现在的 net_mutants.py 重跑")


def runs(r, key) -> str:
    x = r.get(key)
    return f"{x['sets']} / {x['full']} / {x['values']}" if x else "–"


def stops(r) -> str:
    """每种停法各几组：两边的原因（跑满的写 -）。"""
    c = Counter((s[2] or "-", s[4] or "-") for s in r["official_run"]["stops"])
    return "; ".join(f"({a}, {b}): {n}" for (a, b), n in sorted(c.items())) or "–"


def outcome(rs) -> dict:
    """官方解释器那一步的汇总。official_run 是照原样跑的，official_noassert 是两边去掉断言再跑的。"""
    d = {"records": len(rs), "official_different": sum(1 for r in rs if r["official_diff"] is True),
         "official_same": sum(1 for r in rs if r["official_diff"] is False),
         "official_not_compared": sum(1 for r in rs if r["official_diff"] is None),
         "same_but_no_output_values": sum(1 for r in rs if r["official_diff"] is False and not any(
             r[k]["values"] for k in ("official_run", "official_noassert") if k in r))}
    for key in ("official_run", "official_noassert"):
        xs = [r[key] for r in rs if key in r]
        d[key] = {"records": len(xs), "records_with_values": sum(1 for x in xs if x["values"]),
                  "different": sum(1 for x in xs if x["diff"] is True),
                  "sets_in_records_with_values": sum(x["sets"] for x in xs if x["values"]),
                  **{k: sum(x[k] for x in xs) for k in ("sets", "full", "values", "empty", "errors")},
                  "internal_leftovers_differ": sum(1 for x in xs if not x["left_same"]),
                  "stops": dict(Counter(f"{s[2] or '-'}/{s[4] or '-'}" for x in xs for s in x["stops"]))}
    return d


def main():
    out_md = Path(sys.argv[1])
    args = dict(a.split("=", 1) for a in sys.argv[2:])
    md, js = ["# ViaProc 第二版结果表", ""], {}

    if "third" in args:
        recs = load(args["third"])
        cols = ["package", "proc", "variant"]
        data = {}
        for kind in ("pairs", "mutants"):
            for c in cols:
                rs = [r for r in recs if r["kind"] == kind and corpus_of(r["a"] if kind == "pairs" else r["a"]) == c]
                eq = [r for r in rs if r.get("third") == "EQUIVALENT"]
                data[(kind, c)] = {
                    "records": len(rs),
                    "equivalent": len(eq),
                    "checked_by_both": sum(1 for r in eq if r.get("check_level") == "all" and not r.get("refuted")),
                    "with_lin": sum(1 for r in eq if r.get("lin")),
                    "unknown": sum(1 for r in rs if r.get("third") == "UNKNOWN"),
                    "error": sum(1 for r in rs if r.get("third") == "ERROR"),
                    "time_med": med([r["total_s"] for r in rs]),
                    "time_max": mx([r["total_s"] for r in rs]),
                }
        js["third"] = {f"{k}/{c}": v for (k, c), v in data.items()}
        rows = []
        for kind, label in (("pairs", "optimizer pairs"), ("mutants", "mutants")):
            for key, name in (("records", "previously UNKNOWN"), ("equivalent", "now EQUIVALENT"),
                              ("checked_by_both", "of these, checked by both"), ("with_lin", "of these, using lin"),
                              ("unknown", "still UNKNOWN"), ("error", "ERROR"),
                              ("time_med", "time med (s)"), ("time_max", "time max (s)")):
                rows.append((f"{label}: {name}", [data[(kind, c)][key] for c in cols]))
        md += ["## T1. 第三轮补跑：以前判 UNKNOWN 的记录", "", table(rows, cols, ""), ""]
        reasons = Counter((r.get("reason") or "").split("（")[0].split("；")[-1][:60] for r in recs
                          if r.get("third") == "UNKNOWN")
        md += ["仍为 UNKNOWN 的原因（最后一段，前 60 字）：", ""]
        md += [f"- {n} 条：{k}" for k, n in reasons.most_common()]
        md += [""]
        js["third_reasons"] = dict(reasons)

    if "arith" in args:
        v2 = {r["tag"]: r for r in load(args["arith"]) if r["mode"] == "ignore"}
        v1 = {r["tag"]: r for r in load(args.get("arith_v1", ""))} if args.get("arith_v1") else {}
        rows, jj = [], {}
        for tag in sorted(v2):
            r = v2[tag]
            st = r.get("prove_stats", {})
            cs = r.get("cert_size", {})
            t = r.get("times", {})
            row = {
                "leaves": f"{st.get('leaves_a')} → {st.get('leaves_b')}",
                "bits": f"{st.get('bits_a')} → {st.get('bits_b')}",
                "v1": v1.get(tag, {}).get("verdict", "–"),
                "v2": r["verdict"] + (" (both)" if r.get("check_level") == "all" else ""),
                "side": cs.get("side", "–"),
                "prove3_s": t.get("prove3", "–"),
                "check_s": t.get("check3", t.get("check", "–")),
                "total_s": t.get("total"),
            }
            jj[tag] = row
            rows.append((tag, list(row.values())))
        js["arith"] = jj
        md += ["## T2. 状态重编码小语料（bench/arith）", "",
               table(rows, ["state leaves", "state bits", "v1 (no third round)", "v2", "side constraints",
                            "third round (s)", "check (s)", "total (s)"], "design"), ""]
        if "arith_mut" in args:
            ms = load(args["arith_mut"], "mutants")
            c = Counter(r.get("verdict") for r in ms)
            eq = [r for r in ms if r.get("verdict") == "EQUIVALENT"]
            off_diff = sum(1 for r in eq if any(o.get("result") == "different" for o in r.get("official", [])))
            js["arith_mutants"] = dict(c, equivalent_but_official_different=off_diff)
            md += [f"负例：{dict(c)}；ViaProc 判等价、官方有限步检查却查出不同的：{off_diff}", ""]

    if "net" in args:
        # 只算真的走了网络那条路的记录（hunt 的 --only 按名字片段挑，会顺带挑进几个单 proc 的配对）
        dirs = [Path(x) for x in args["net"].split(",") if Path(x).is_dir()]
        recs = [r for r in load(args["net"]) if r["mode"] == "ignore" and "network" in r]
        cols = sorted({corpus_of(r["a"]) for r in recs})
        data = {}
        for c in cols:
            rs = [r for r in recs if corpus_of(r["a"]) == c]
            eq = [r for r in rs if r["verdict"] == "EQUIVALENT"]
            unk = Counter(net_reason(r) for r in rs if r["verdict"] == "UNKNOWN")
            nw = [r["network"] for r in eq]
            data[c] = {
                "pairs": len(rs),
                "equivalent": len(eq),
                "equivalent_not_by_both": sum(1 for r in eq if r.get("check_level") != "all"),
                "unknown": sum(unk.values()),
                "unknown_unordered": unk["unordered"],
                "unknown_same_channel": unk["same_channel"],
                "unknown_other": unk["other"],
                "other_verdicts": len(rs) - len(eq) - sum(unk.values()),
                "instances": sum(n["instances"] for n in nw),
                "internal_channels": sum(n["internal_channels"] for n in nw),
                "proc_pairs": sum(len(n["pairs"]) for n in nw),
                "proc_pairs_by_content": distinct_pairs(eq, dirs),
                "lin_pairs": sum(1 for n in nw for p in n["pairs"] if p.get("cert_format") == "viaproc-cert/2"),
                "time_med": med([r["times"]["total"] for r in eq]),
                "time_max": mx([r["times"]["total"] for r in eq]),
            }
        js["net"] = data
        names = [("pairs", "out of scope in version 1"),
                 ("equivalent", "EQUIVALENT"),
                 ("equivalent_not_by_both", "of these, some proc pair not checked by both solvers"),
                 ("unknown_unordered", "UNKNOWN: some operations of a proc are not ordered"),
                 ("unknown_same_channel", "UNKNOWN: several operations on one channel, ordered differently"),
                 ("unknown_other", "UNKNOWN: any other reason"), ("other_verdicts", "any other verdict"),
                 ("instances", "in the EQUIVALENT packages: proc instances"),
                 ("internal_channels", "internal channels"),
                 ("proc_pairs", "proc pairs, counted per package"),
                 ("proc_pairs_by_content", "proc pairs, distinct by content"),
                 ("lin_pairs", "proc pairs whose certificate uses lin"),
                 ("time_med", "time to a verdict, EQUIVALENT: median (s)"), ("time_max", "maximum (s)")]
        md += ["## T3. 多 proc 的包", "", table([(n, [data[c][k] for c in cols]) for k, n in names], cols, ""), ""]
        rest = [r for r in recs if r["verdict"] != "EQUIVALENT"]
        if rest:
            md += ["没判等价的：", ""] + [f"- `{r['tag']}`：{r['verdict']}（{net_reason(r)}）{(r.get('reason') or '')[:200]}"
                                        for r in rest] + [""]

    if "net_mut" in args:
        ms = load(args["net_mut"])
        valid = [r for r in ms if r.get("verdict") != "INVALID_MUTANT"]
        new_format(valid, args["net_mut"])
        eq = [r for r in valid if r["verdict"] == "EQUIVALENT"]
        unk = [r for r in valid if r["verdict"] == "UNKNOWN"]
        d = {
            "mutants": len(ms), "invalid": len(ms) - len(valid), "valid": len(valid),
            "packages_with_mutants": len({r["tag"] for r in ms}),
            "verdicts": dict(Counter(r["verdict"] for r in valid)),
        }
        for name, rs in (("equivalent", eq), ("unknown", unk)):
            d[name] = dict(outcome(rs),
                           reaches_send_or_receive=sum(1 for r in rs if {"send", "receive", "?"} & set(r["reach"])),
                           reaches_only=dict(Counter("+".join(r["reach"]) or "nothing" for r in rs
                                                     if not {"send", "receive", "?"} & set(r["reach"]))))
        d["equivalent"]["strict_verdicts"] = dict(Counter(r.get("strict_verdict", "not run") for r in eq))
        js["net_mutants"] = d
        md += ["## T4. 多 proc 包的负例", "", "```", json.dumps(d, ensure_ascii=False, indent=1), "```", "",
               "判等价的负例逐条：", "",
               table([(f"{r['tag']} m{r['mutant']}",
                       [r["desc"].replace("|", "/"), "+".join(r["reach"]) or "nothing", runs(r, "official_run"),
                        runs(r, "official_noassert"), r.get("strict_verdict", "not run")]) for r in eq],
                     ["change", "reaches", "as is: sets / full / values", "asserts removed: sets / full / values",
                      "strict"], "mutant"), ""]
        js["net_mutants_equivalent"] = [{k: r.get(k) for k in ("tag", "mutant", "desc", "reach", "official_diff",
                                                               "official_run", "official_noassert", "strict_verdict",
                                                               "strict_reason")} for r in eq]

    if "net_orig" in args:
        rs = load(args["net_orig"])
        new_format(rs, args["net_orig"])
        d = outcome(rs)
        js["net_originals"] = d
        md += ["## T5. 判等价的多 proc 包，官方解释器跑两边比输出", "", "```",
               json.dumps(d, ensure_ascii=False, indent=1), "```", "",
               table([(r["tag"], [runs(r, "official_run"), stops(r), runs(r, "official_noassert")]) for r in rs],
                     ["as is: sets / full / values", "stops (A, B): sets", "asserts removed: sets / full / values"],
                     "package"), ""]

    out_md.write_text("\n".join(md) + "\n")
    out_md.with_suffix(".json").write_text(json.dumps(js, ensure_ascii=False, indent=1) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
