"""命令行入口。

  python -m viaproc prove  A.ir B.ir -o out/
  python -m viaproc check  A.ir B.ir out/cert.json
  python -m viaproc replay A.ir B.ir out/cex.json
  python -m viaproc steps  A.ir -o out/          （逐优化步验证）
  python -m viaproc check-steps out/
  python -m viaproc check-net A.ir B.ir out/      （多 proc 的包：复查网络证书）
  python -m viaproc hunt   corpus/ -o results/
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from . import bmc as bmc_mod
from . import check as check_mod
from . import ir, mutate, xls
from .run import Options, analyze

sys.setrecursionlimit(100000)


def _opts(a) -> Options:
    return Options(mode=a.mode, obs_recv=not a.no_recv, prove_budget=a.budget, query_timeout=a.query_timeout,
                   bmc_depth=a.bmc_depth, bmc_budget=a.bmc_budget, do_check=not a.no_check,
                   check_timeout=a.check_timeout, official_replay=not a.no_official, seed=a.seed,
                   lemmas=a.lemmas, second_round=not a.no_second_round,
                   third_round=not a.no_second_round and not a.no_third_round)


def _add_common(p):
    p.add_argument("--mode", choices=["ignore", "assume", "strict"], default="ignore",
                   help="断言怎么处理：ignore 不管（同官方）；assume 只比断言成立的执行；strict 断言结果也要一致")
    p.add_argument("--no-recv", action="store_true", help="不比较'数据有没有被收走'（官方检查就不比这项）")
    p.add_argument("--budget", type=float, default=300.0, help="证明阶段总时间上限（秒）")
    p.add_argument("--query-timeout", type=float, default=30.0, help="单次求解超时（秒）")
    p.add_argument("--bmc-depth", type=int, default=12, help="找差异最多展开多少次激活")
    p.add_argument("--bmc-budget", type=float, default=120.0)
    p.add_argument("--check-timeout", type=float, default=300.0)
    p.add_argument("--no-check", action="store_true", help="不复查证书（不建议）")
    p.add_argument("--no-official", action="store_true", help="不调用官方解释器重放")
    p.add_argument("--seed", type=int, default=20261213)
    p.add_argument("--lemmas", choices=["on", "auto", "off"], default="on",
                   help="中间对应点：on 一开始就用（默认）；auto 求解器吃力时才用；off 不用")
    p.add_argument("--no-second-round", action="store_true",
                   help="第一轮没证出来、也没找到差异时，不再用第二轮的设置重证（默认会再证一次，另给 --budget 这么多时间）")
    p.add_argument("--no-third-round", action="store_true",
                   help="第二轮也没证出来时，不再加上状态之间的算术关系重证（默认会再证一次，另给 --budget 这么多时间）")


def _save(out_dir: Path, res: dict):
    out_dir.mkdir(parents=True, exist_ok=True)
    slim = {k: v for k, v in res.items() if k not in ("cert", "cex", "net_cert", "net_pair_certs")}
    (out_dir / "result.json").write_text(json.dumps(slim, indent=1, ensure_ascii=False))
    if res.get("cert"):
        (out_dir / "cert.json").write_text(json.dumps(res["cert"], indent=1))
    if res.get("cex"):
        (out_dir / "cex.json").write_text(json.dumps(res["cex"], indent=1, ensure_ascii=False))
    if res.get("net_cert"):
        (out_dir / "net.json").write_text(json.dumps(res["net_cert"], indent=1))
        for name, cert in res["net_pair_certs"].items():
            (out_dir / name).parent.mkdir(parents=True, exist_ok=True)
            (out_dir / name).write_text(json.dumps(cert, indent=1))


def _describe(res: dict) -> str:
    v = res["verdict"]
    lines = [v]
    if v == "EQUIVALENT" and res.get("network"):
        nw = res["network"]
        lines.append(f"  proc 网络: {nw['instances']} 个实例、{nw['internal_channels']} 条内部通道，"
                     f"拆成 {len(nw['pairs'])} 对单 proc，每一对都判等价、证书两个求解器都确认（网络证书 net.json）")
    elif v == "EQUIVALENT":
        ck = res.get("check")
        if ck:
            ob = ck["obligations"]
            lines.append("  证书复查: " + "  ".join(
                f"{k}: z3={r.get('z3')} bitwuzla={r.get('bitwuzla')}" for k, r in ob.items()))
            lm = ck.get("lemmas", {})
            if lm.get("count"):
                lines.append(f"  中间对应点 {lm['count']} 条: 两个求解器都确认 {lm['all']}，只一个确认 {lm['some']}，"
                             f"没确认 {lm['none']}，被否决 {lm['sat']}")
        else:
            lines.append("  证书没有复查（--no-check）")
        if res.get("conflict_free") is not True:
            lines.append("  注意: 没能证明'同一通道一次激活不会多次收发'，结论只在这个前提下成立")
        st = res.get("prove_stats", {})
        lines.append(f"  状态位 {st.get('bits_a')} -> {st.get('bits_b')}；剔除 {st.get('rounds')} 轮；"
                     f"证书里 {len(res['cert']['map'])} 条映射、{len(res['cert']['side'])} 条附加约束、"
                     f"{len(res['cert'].get('lemmas', []))} 条中间对应点")
    elif v == "DIFFERENT":
        cex = res["cex"]
        lines.append(f"  第 {cex['step']} 次激活（从 0 数）不一样: {', '.join(cex['what'])}；来源 {res.get('found_by')}")
        rp = res.get("replay", {})
        if res.get("confirmed_official") is True:
            d = rp.get("official_first_diff") or rp.get("extended", {}).get("official_first_diff")
            lines.append("  官方解释器重放: 两边输出确实不同" + (f"  {json.dumps(d, ensure_ascii=False)}" if d else ""))
        elif res.get("confirmed_official") is False:
            lines.append(f"  官方解释器重放: 输出上没看出不同（A: {rp.get('official_a')}  B: {rp.get('official_b')}）；"
                         "差异已在本工具的具体模拟上重现")
        else:
            lines.append("  没有用官方解释器重放；差异已在本工具的具体模拟上重现")
    if res.get("reason"):
        lines.append("  说明: " + res["reason"])
    lines.append(f"  用时 {res['times']}")
    return "\n".join(lines)


def cmd_prove(a) -> int:
    res = analyze(a.a, a.b, _opts(a))
    if a.out:
        _save(Path(a.out), res)
    print(_describe(res))
    return {"EQUIVALENT": 0, "DIFFERENT": 1, "UNKNOWN": 2}.get(res["verdict"], 3)


def _cert_scope(cert: dict, solvers) -> str:
    return (f"mode={cert.get('mode')} obs_recv={str(bool(cert.get('obs_recv', True))).lower()} "
            f"solvers={','.join(solvers)}")


def _scope_problem(a, cert: dict) -> str:
    """--expect-mode / --require-recv：证书证明的等价不是调用方要的那种时，说明原因。"""
    if getattr(a, "expect_mode", None) and cert.get("mode") != a.expect_mode:
        return f"证书的 mode 是 {cert.get('mode')}，要求的是 {a.expect_mode}"
    if getattr(a, "require_recv", False) and not cert.get("obs_recv", True):
        return "证书没有比较「收没收走」（obs_recv=false），要求比较"
    return ""


def cmd_check(a) -> int:
    """退出码：0 = 要求的每个求解器都确认、conflict_free 为真、且用了 z3 和 bitwuzla 两个；
    1 = 被拒或没确认；2 = 只被一个求解器确认（另一个超时），或者只用了一个求解器；
    3 = 主要几条都确认了，但"同一通道一次激活不会多次收发"没证出来。"""
    ta, tb = Path(a.a).read_text(), Path(a.b).read_text()
    cert = json.loads(Path(a.cert).read_text())
    solvers = tuple(a.solvers.split(","))
    bad = _scope_problem(a, cert)
    if bad:
        print(f"REJECTED\n  {bad}")
        return 1
    try:
        ck = check_mod.check_certificate(ta, tb, cert, solvers=solvers, timeout_s=a.timeout, dump_dir=a.dump_smt)
    except check_mod.CertError as e:
        print(f"REJECTED\n  证书不合法: {e}")
        return 1
    for name, rec in ck["obligations"].items():
        print(f"  {name:9s} " + "  ".join(f"{k}={v}" for k, v in rec.items()))
    lm = ck["lemmas"]
    if lm["count"]:
        print(f"  lemma     共 {lm['count']} 条: 两个求解器都确认 {lm['all']}，只一个确认 {lm['some']}，"
              f"没确认 {lm['none']}，被否决 {lm['sat']}  z3_s={lm['z3_s']} bitwuzla_s={lm['bitwuzla_s']}")
        for name, rec in lm["not_all"].items():
            print(f"  {name} " + "  ".join(f"{k}={v}" for k, v in rec.items()))
    scope = f"{_cert_scope(cert, solvers)} conflict_free={str(ck['conflict_free']).lower()}"
    if not ck["ok_any"]:
        print(("REJECTED" if ck["refuted"] else "NOT CONFIRMED（求解器超时）") + f"  {scope}")
        return 1
    if not ck["ok"]:
        print(f"CERTIFIED-BY-ONE（每条至少一个求解器确认，另一个超时）  {scope}")
        return 2
    if ck["conflict_free"] is not True:
        print(f"CERTIFIED（但'不会多次收发'那条没证出来，结论只在该前提下成立）  {scope}")
        return 3
    print(f"CERTIFIED  {scope}")
    return 0 if {"z3", "bitwuzla"} <= set(solvers) else 2


def cmd_check_net(a) -> int:
    from . import net
    ta, tb = Path(a.a).read_text(), Path(a.b).read_text()
    d = Path(a.dir)
    rec = json.loads((d / "net.json").read_text())

    def load(rel: str) -> dict:
        p = (d / rel).resolve()
        if d.resolve() not in p.parents:
            raise net.NetError(f"证书路径跑出了目录: {rel}")
        return json.loads(p.read_text())
    solvers = tuple(a.solvers.split(","))
    if a.expect_mode and rec.get("mode") != a.expect_mode:
        print(f"REJECTED\n  网络证书的 mode 是 {rec.get('mode')}，要求的是 {a.expect_mode}")
        return 1
    try:
        res = net.check_net(ta, tb, rec, load, solvers=solvers, timeout_s=a.timeout)
    except net.NetError as e:
        print(f"REJECTED\n  网络证书不合法: {e}")
        return 1
    info = res["info"]
    print(f"  网络: {info['instances']} 个实例、{info['internal_channels']} 条内部通道、{info['pairs']} 对单 proc"
          "（两边通道操作的先后已核对相同）")
    for r in res["pairs"]:
        print(f"  {r['status']:14s} {r['proc_a']}（{len(r['instances'])} 个实例） {r.get('why', '')}")
    scope = f"mode={rec.get('mode')} obs_recv=true solvers={','.join(solvers)} conflict_free=true"
    if not res["ok"]:
        print("REJECTED")
        return 1
    print(f"CERTIFIED  {scope}")
    return 0 if {"z3", "bitwuzla"} <= set(solvers) else 2


def cmd_replay(a) -> int:
    pa, pb = ir.parse_package(Path(a.a).read_text()), ir.parse_package(Path(a.b).read_text())
    cex = json.loads(Path(a.cex).read_text())
    if cex["a"]["sha256"] != pa.sha256 or cex["b"]["sha256"] != pb.sha256:
        print("反例文件和给的 IR 对不上（sha256 不同）")
        return 3
    if cex["source"] == "free-sim":
        fr = bmc_mod.free_replay(pa, pb, cex)
        print(json.dumps({"free_first_diff": fr}, indent=1, ensure_ascii=False))
        return 0 if fr else 1
    rp = bmc_mod.replay(pa, pb, a.a, a.b, cex, official=not a.no_official, extra_ticks=a.extra_ticks)
    print(json.dumps(rp, indent=1, ensure_ascii=False))
    ok = rp.get("official_outputs_differ") if not a.no_official else rp["internal_first_diff"] is not None
    print("CONFIRMED" if ok else "NOT CONFIRMED")
    return 0 if ok else 1


def cmd_steps(a) -> int:
    from dataclasses import replace

    from . import steps as steps_mod
    opt = replace(_opts(a), prove_budget=a.step_budget, bmc_budget=min(a.bmc_budget, a.step_budget),
                  deep_sim_budget=min(15.0, a.step_budget))

    def show(rec):
        lv = f" 复查 {rec['check_level']}" if rec.get("check_level") else ""
        print(f"  第 {rec['index']:3d} 步 {rec['verdict']:10s}{lv} {rec.get('secs')}s  {' + '.join(rec['passes'])}", flush=True)

    try:
        s = steps_mod.run_steps(a.raw, a.out, opt, total_budget=a.budget, expect_path=a.expect,
                                keep_dump=a.keep_dump, progress=show)
    except (ValueError, RuntimeError) as e:
        print(f"ERROR\n  {e}")
        return 3
    c = s["counts"]
    print(s["verdict"] + (f"（每一步的证书复查: {s['check_level']}）" if s.get("check_level") else ""))
    print(f"  优化器导出 {s['dump_files']} 份中间 IR，内容不同的 {s['distinct']} 份，共 {c['steps']} 步："
          f"等价 {c['equivalent']}，不同 {c['different']}，没判出 {c['unknown']}；跳过读不了的中间 IR {c['skipped_intermediates']} 份")
    for b in s["bad_steps"]:
        print(f"  第 {b['index']} 步两边不一样，这一步是优化器的: {' + '.join(b['passes'])}（反例在 steps/{b['index']:03d}/cex.json）")
    for b in s["unknown_steps"]:
        print(f"  第 {b['index']} 步没判出: {' + '.join(b['passes'])}  {b.get('reason') or ''}")
    if "expect_matches" in s:
        print("  链的终点和 --expect 给的文件" + ("相同" if s["expect_matches"] else "不同（--expect 的文件不是这份输入用默认优化得到的结果）"))
    print(f"  用时 {s['total_s']}s，结果在 {a.out}/steps.json")
    return {"EQUIVALENT": 0, "DIFFERENT_STEP": 1}.get(s["verdict"], 2)


def cmd_check_steps(a) -> int:
    from . import steps as steps_mod
    r = steps_mod.check_chain(a.dir, timeout_s=a.timeout, solvers=tuple(a.solvers.split(",")),
                              raw_path=a.raw, opt_path=a.opt)
    if not r["ok"]:
        print(f"REJECTED\n  {r['reason']}")
        return 1
    tail = "" if r["conflict_free"] else "（但有的步'不会多次收发'那条没过，结论只在该前提下成立）"
    print(f"  共 {len(r['steps'])} 步，每一步的证书都通过了复查，首尾相接从输入连到优化器的最终输出")
    print(("CERTIFIED" if r["level"] == "all" else "CERTIFIED-BY-ONE（有的步只有一个求解器确认，另一个超时）") + tail)
    return 0


# ---------------------------------------------------------------- 批量
def _wait_for_memory():
    """几个进程同时跑时，防止一起撞上大题把内存吃光：系统可用内存低于 VIAPROC_MIN_FREE_MB（单位 MB）就先等，
    最多等 20 分钟。没设这个环境变量就不等。只推迟"什么时候开始"，不计入任何一项用时。"""
    need = int(os.environ.get("VIAPROC_MIN_FREE_MB", "0") or 0)
    if need <= 0:
        return
    t_end = time.time() + 1200
    while time.time() < t_end:
        try:
            with open("/proc/meminfo") as fh:
                avail = next((int(l.split()[1]) // 1024 for l in fh if l.startswith("MemAvailable:")), None)
        except OSError:
            return
        if avail is None or avail >= need:
            return
        time.sleep(5 + (os.getpid() % 7))


def _pairs(corpus: Path, only: str, shard: str = "", exclude: str = ""):
    """shard 形如 "2/4"：只处理第 2 份（从 0 数，共 4 份），方便几个进程同时跑。"""
    si, sn = (int(x) for x in shard.split("/")) if shard else (0, 1)
    k = 0
    for d in sorted(corpus.iterdir()):
        if d.is_dir() and (d / "raw.ir").exists() and (d / "opt.ir").exists():
            if only and not any(o in d.name for o in only.split(",")):
                continue
            if exclude and any(o in d.name for o in exclude.split(",") if o):
                continue
            k += 1
            if (k - 1) % sn != si:
                continue
            yield d


def _log_paths(out: Path, stem: str, shard: str):
    """(本进程写的日志文件, 已有的全部日志文件)。分片时各写各的文件，汇总时一起读。"""
    mine = out / (f"{stem}.shard{shard.split('/')[0]}.jsonl" if shard else f"{stem}.jsonl")
    return mine, sorted(out.glob(f"{stem}*.jsonl"))


def _slim(res: dict) -> dict:
    r = {k: v for k, v in res.items() if k not in ("cert", "cex", "traceback", "net_cert", "net_pair_certs")}
    if res.get("cert"):
        r["cert_size"] = {"map": len(res["cert"]["map"]), "side": len(res["cert"]["side"]),
                          "lemmas": len(res["cert"].get("lemmas", []))}
    if res.get("cex"):
        r["cex_brief"] = {k: res["cex"][k] for k in ("step", "what", "source")}
    return r


def cmd_hunt(a) -> int:
    corpus, out = Path(a.corpus), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    log_path, existing = _log_paths(out, "pairs", a.shard)
    done = set()
    for lp in existing:
        for line in lp.read_text().splitlines():
            rec = json.loads(line)
            done.add((rec["tag"], rec["mode"]))
    modes = a.modes.split(",")
    depths = [int(x) for x in a.official_depths.split(",") if x]
    with log_path.open("a") as log:
        for d in _pairs(corpus, a.only, a.shard, a.exclude):
            for mode in modes:
                if (d.name, mode) in done:
                    continue
                a.mode = mode
                _wait_for_memory()
                res = analyze(str(d / "raw.ir"), str(d / "opt.ir"), _opts(a))
                res["tag"] = d.name
                _save(out / "pairs" / d.name / mode, res)
                if mode == modes[0] and depths and res["verdict"] != "UNSUPPORTED":
                    off = []
                    for n in depths:
                        _wait_for_memory()
                        r, dt = xls.official_bounded_check(str(d / "raw.ir"), str(d / "opt.ir"), n,
                                                           timeout=a.official_timeout)
                        off.append({"n": n, "result": r, "secs": round(dt, 3)})
                        if r == "timeout" or r.startswith("error"):
                            break
                    res["official"] = off
                log.write(json.dumps(_slim(res), ensure_ascii=False) + "\n")
                log.flush()
                print(f"{res['verdict']:11s} {mode:7s} {d.name[:50]:50s} {res['times']['total']:7.1f}s "
                      f"{(res.get('reason') or '')[:80]}", flush=True)
    return 0


def cmd_mutants(a) -> int:
    """对每个配对：把优化后的 IR 改坏若干处，看能不能查出来（原始 IR 对 改坏的 IR）。"""
    corpus, out = Path(a.corpus), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    log_path, existing = _log_paths(out, "mutants", a.shard)
    done = set()
    for lp in existing:
        for line in lp.read_text().splitlines():
            rec = json.loads(line)
            done.add((rec["tag"], rec["mutant"]))
    depths = [int(x) for x in a.official_depths.split(",") if x]
    with log_path.open("a") as log:
        for d in _pairs(corpus, a.only, a.shard, a.exclude):
            raw = d / "raw.ir"
            text = (d / "opt.ir").read_text()
            try:
                ir.parse_package(text)
            except Exception:  # noqa
                continue
            for k, mu in enumerate(mutate.mutants(text, a.per_pair, a.seed)):
                if (d.name, k) in done:
                    continue
                mdir = out / "mutants" / d.name / f"m{k:02d}"
                mdir.mkdir(parents=True, exist_ok=True)
                mpath = mdir / "mutant.ir"
                mpath.write_text(mu.text)
                rec = {"tag": d.name, "mutant": k, "kind": mu.kind, "desc": mu.desc, "line": mu.line_no + 1}
                # 官方工具认不认这份改过的 IR（同时拿到官方有限步检查的结论）
                off = []
                valid = True
                for n in depths:
                    _wait_for_memory()
                    r, dt = xls.official_bounded_check(str(raw), str(mpath), n, timeout=a.official_timeout)
                    off.append({"n": n, "result": r, "secs": round(dt, 3)})
                    if r.startswith("error"):
                        valid = False
                    if r != "equivalent":
                        break
                rec["official"] = off
                if not valid:
                    rec["verdict"] = "INVALID_MUTANT"
                else:
                    _wait_for_memory()
                    res = analyze(str(raw), str(mpath), _opts(a))
                    _save(mdir, res)
                    rec.update(_slim(res))
                log.write(json.dumps(rec, ensure_ascii=False) + "\n")
                log.flush()
                print(f"{rec['verdict']:14s} {d.name[:40]:40s} m{k:02d} {mu.kind:5s} "
                      f"官方: {off[-1]['result'][:12]}@{off[-1]['n']}  {mu.desc[:60]}", flush=True)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="viaproc", description="XLS proc 优化前后无界等价验证（带可复查证书）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("prove", help="判断两份 IR 是否等价")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("-o", "--out", help="输出目录（result.json、cert.json 或 cex.json）")
    _add_common(p)
    p.set_defaults(fn=cmd_prove)

    p = sub.add_parser("check", help="独立复查证书")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("cert")
    p.add_argument("--solvers", default="z3,bitwuzla")
    p.add_argument("--timeout", type=float, default=300.0)
    p.add_argument("--dump-smt", help="把每条待查的式子另存成 SMT-LIB 文件，方便换别的求解器再查")
    p.add_argument("--expect-mode", choices=["ignore", "assume", "strict"],
                   help="要求证书证明的是这种断言口径下的等价，不是就拒收")
    p.add_argument("--require-recv", action="store_true", help="要求证书比较了「收没收走」（obs_recv=true），不是就拒收")
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("check-net", help="独立复查多 proc 包的网络证书（prove 输出目录里的 net.json 和 certs/）")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("dir")
    p.add_argument("--solvers", default="z3,bitwuzla")
    p.add_argument("--timeout", type=float, default=300.0)
    p.add_argument("--expect-mode", choices=["ignore", "assume", "strict"],
                   help="要求网络证书证明的是这种断言口径下的等价，不是就拒收")
    p.set_defaults(fn=cmd_check_net)

    p = sub.add_parser("replay", help="重放反例")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("cex")
    p.add_argument("--no-official", action="store_true")
    p.add_argument("--extra-ticks", type=int, default=0)
    p.set_defaults(fn=cmd_replay)

    p = sub.add_parser("steps", help="逐优化步验证：把优化器走过的每一步单独证明、单独出证书")
    p.add_argument("raw", help="优化前的 IR（由本命令调用官方 opt_main 来优化）")
    p.add_argument("-o", "--out", required=True, help="输出目录（steps.json、每一份中间 IR、每一步的证书或反例）")
    p.add_argument("--step-budget", type=float, default=60.0, help="每一步证明阶段的时间上限（秒）")
    p.add_argument("--expect", help="已有的优化后 IR；给了就核对链的终点是不是它")
    p.add_argument("--keep-dump", action="store_true", help="保留优化器导出的全部原始文件（默认验完就删）")
    _add_common(p)
    p.set_defaults(fn=cmd_steps, budget=3600.0)

    p = sub.add_parser("check-steps", help="独立复查 steps 命令的输出目录（整条链）")
    p.add_argument("dir")
    p.add_argument("--raw", help="优化前的 IR；给了就核对链的第一份是不是它")
    p.add_argument("--opt", help="优化后的 IR；给了就核对链的最后一份是不是它")
    p.add_argument("--solvers", default="z3,bitwuzla")
    p.add_argument("--timeout", type=float, default=300.0)
    p.set_defaults(fn=cmd_check_steps)

    p = sub.add_parser("hunt", help="批量扫一个语料目录（每个子目录含 raw.ir 和 opt.ir）")
    p.add_argument("corpus")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--modes", default="ignore")
    p.add_argument("--only", default="", help="只跑名字里含这些字样的配对（逗号分隔）")
    p.add_argument("--exclude", default="", help="跳过名字里含这些字样的配对（逗号分隔）")
    p.add_argument("--shard", default="", help="分片，如 0/4：几个进程同时跑时各跑一份")
    p.add_argument("--official-depths", default="1,2,4,8,16,32,64")
    p.add_argument("--official-timeout", type=float, default=60.0)
    _add_common(p)
    p.set_defaults(fn=cmd_hunt)

    p = sub.add_parser("mutants", help="造负例并统计检出情况")
    p.add_argument("corpus")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--per-pair", type=int, default=5)
    p.add_argument("--only", default="", help="只跑名字里含这些字样的配对（逗号分隔）")
    p.add_argument("--exclude", default="", help="跳过名字里含这些字样的配对（逗号分隔）")
    p.add_argument("--shard", default="", help="分片，如 0/4")
    p.add_argument("--official-depths", default="1,2,4,8,16,32,64")
    p.add_argument("--official-timeout", type=float, default=60.0)
    _add_common(p)
    p.set_defaults(fn=cmd_mutants)

    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
