"""一对 IR 的完整流程：随机找差异 → 无界证明 → 证书复查 → 逐步展开找差异 → 重放。"""
from __future__ import annotations

import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from . import bmc as bmc_mod
from . import check as check_mod
from . import ir
from .bmc import BmcOptions
from .model import check_interfaces
from .prove import ProveOptions, prove, prove_second, prove_third
from .values import to_xls_text


@dataclass
class Options:
    mode: str = "ignore"
    obs_recv: bool = True
    prove_budget: float = 300.0
    query_timeout: float = 30.0
    bmc_depth: int = 12
    bmc_budget: float = 120.0
    do_check: bool = True
    check_timeout: float = 300.0
    official_replay: bool = True
    sim_runs: int = 24
    sim_ticks: int = 24
    sim_budget: float = 30.0  # 随机队列找差异最多花多少秒（大设计上具体模拟很慢）
    deep_sim_ticks: tuple = (256, 2048, 16384)   # 证不出来时，再用很长的随机输入序列找差异
    deep_sim_budget: float = 45.0                # 上面这几档合计最多花多少秒
    seed: int = 20261213
    side_candidates: bool = True
    lemmas: str = "on"        # 中间对应点：on 一开始就用；auto 求解器吃力时才用；off 不用
    second_round: bool = True  # 第一轮没证出来、也没找到差异时，再用第二轮的设置证一次
    third_round: bool = True   # 第二轮也没证出来时，再加上"状态之间的算术关系"证一次（见 prove.prove_third）
    net_stop_at_first: bool = True   # 多 proc 的包：有一对单 proc 证不出来就不再证剩下的（结论已经是 UNKNOWN）


def analyze(a_path: str, b_path: str, opt: Options) -> Dict[str, Any]:
    """返回 dict：verdict 为 EQUIVALENT / DIFFERENT / UNKNOWN / UNSUPPORTED / ERROR 之一。"""
    out: Dict[str, Any] = {"a": str(a_path), "b": str(b_path), "mode": opt.mode, "obs_recv": opt.obs_recv,
                           "times": {}}
    t0 = time.time()
    try:
        _analyze(a_path, b_path, opt, out)
    except ir.Unsupported as e:
        from . import net
        ta, tb = Path(a_path).read_text(), Path(b_path).read_text()
        if net.is_network(ta) and net.is_network(tb):
            try:
                _analyze_net(ta, tb, opt, out)
            except Exception as e2:  # noqa
                out.update(verdict="ERROR", reason=f"{type(e2).__name__}: {e2}",
                           traceback=traceback.format_exc().strip().splitlines()[-6:])
        else:
            out.update(verdict="UNSUPPORTED", reason=str(e))
    except ir.ParseError as e:
        out.update(verdict="ERROR", reason=f"解析失败: {e}")
    except Exception as e:  # noqa
        out.update(verdict="ERROR", reason=f"{type(e).__name__}: {e}",
                   traceback=traceback.format_exc().strip().splitlines()[-6:])
    out["times"]["total"] = round(time.time() - t0, 3)
    return out


def _confirm(pa, pb, a_path, b_path, cex, opt: Options, out):
    """反例必须先在自己的具体模拟上重现，再交官方解释器。"""
    t = time.time()
    rp = bmc_mod.replay(pa, pb, str(a_path), str(b_path), cex, official=opt.official_replay)
    if rp["internal_first_diff"] is None:
        raise RuntimeError("内部错误：找到的反例在具体模拟上重现不了")
    if opt.official_replay and not rp.get("official_outputs_differ"):
        # 这次激活的差异在输出上还看不出来（比如只是"收没收走"不同），补数据多跑几次再看
        for extra, seed in ((8, 1), (24, 2), (64, 3)):
            rp2 = bmc_mod.replay(pa, pb, str(a_path), str(b_path), cex, official=True,
                                 extra_ticks=extra, pad_seed=seed)
            if rp2.get("official_outputs_differ"):
                rp["extended"] = rp2
                break
    out["times"]["replay"] = round(time.time() - t, 3)
    out["replay"] = rp
    ext = rp.get("extended", {})
    out["confirmed_official"] = bool(rp.get("official_outputs_differ") or ext.get("official_outputs_differ")) \
        if opt.official_replay else None
    out.update(verdict="DIFFERENT", cex=cex)


def _analyze(a_path, b_path, opt: Options, out):
    ta, tb = Path(a_path).read_text(), Path(b_path).read_text()
    pa, pb = ir.parse_package(ta), ir.parse_package(tb)
    check_interfaces(pa, pb)
    out["size"] = {"nodes_a": len(pa.proc.nodes), "nodes_b": len(pb.proc.nodes),
                   "state_elems_a": len(pa.proc.state), "state_elems_b": len(pb.proc.state),
                   "channels": len(pa.proc.channels)}

    # 1. 随机队列，便宜地先找一遍差异
    t = time.time()
    info: Dict[str, Any] = {}
    cex = bmc_mod.fifo_random_search(pa, pb, opt.mode, opt.obs_recv, opt.sim_runs, opt.sim_ticks, opt.seed,
                                     budget=opt.sim_budget, info=info)
    out["times"]["fifo_sim"] = round(time.time() - t, 3)
    out["fifo_sim_runs"] = info.get("runs_done")
    if cex is not None:
        out["found_by"] = "fifo-sim"
        return _confirm(pa, pb, a_path, b_path, cex, opt, out)

    # 2. 无界证明（第一轮；第二轮放在后面第 5 步，先把便宜的找差异手段用完）
    def run_prove(lemmas: str, second: bool = False, third: bool = False):
        po = ProveOptions(mode=opt.mode, obs_recv=opt.obs_recv, budget=opt.prove_budget,
                          query_timeout=opt.query_timeout, seed=opt.seed,
                          side_candidates=opt.side_candidates, lemmas=lemmas, second_round=False)
        if third:
            return prove_third(pa, pb, po)
        return prove_second(pa, pb, po) if second else prove(pa, pb, po)

    def accept(pr, tag: str = "") -> None:
        """证明搜索给出了证书：独立复查，定结论。"""
        out["cert"] = pr.cert
        out["conflict_free"] = pr.cert["conflict_free"]
        if opt.do_check:
            t = time.time()
            ck = check_mod.check_certificate(ta, tb, pr.cert, timeout_s=opt.check_timeout)
            out["times"]["check" + tag] = round(time.time() - t, 3)
            if (ck["level"] != "all" and not ck["refuted"] and opt.lemmas == "auto" and not pr.cert["lemmas"]
                    and not tag):
                # 证书整题复查时有求解器没查完：改用带中间对应点的证书再来一次，取复查结果更好的那份
                t = time.time()
                pr2 = run_prove("on")
                out["times"]["prove_lemmas"] = round(time.time() - t, 3)
                if pr2.verdict == "EQUIVALENT":
                    t = time.time()
                    ck2 = check_mod.check_certificate(ta, tb, pr2.cert, timeout_s=opt.check_timeout)
                    out["times"]["check_lemmas"] = round(time.time() - t, 3)
                    rank = {"all": 2, "some": 1, "fail": 0}
                    out["first_try"] = {"check_level": ck["level"], "obligations": ck["obligations"]}
                    if rank[ck2["level"]] > rank[ck["level"]] and not ck2["refuted"]:
                        pr, ck = pr2, ck2
                        out["cert"] = pr.cert
                        out["conflict_free"] = pr.cert["conflict_free"]
                        out["prove_stats"] = pr.stats
            out["check"] = ck
            out["check_level"] = ck["level"]
            if ck["refuted"]:
                out.update(verdict="UNKNOWN", reason="证书被独立复查否决（证明搜索代码有问题，需排查）")
                return
            if not ck["ok_any"]:
                out.update(verdict="UNKNOWN", reason="证书找到了，但复查时两个求解器都没在时限内查完")
                return
            out["conflict_free"] = ck["conflict_free"]
        out["verdict"] = "EQUIVALENT"

    t = time.time()
    pr = run_prove(opt.lemmas)
    out["times"]["prove"] = round(time.time() - t, 3)
    out["prove_stats"] = pr.stats
    if pr.verdict == "EQUIVALENT":
        return accept(pr)

    # 3. 很长的随机输入序列：有的差异要很多次激活之后才出现（计数器绕回之类），逐步展开够不着
    if opt.deep_sim_budget > 0 and opt.deep_sim_ticks:
        t = time.time()
        deep, cex = [], None
        for ticks in opt.deep_sim_ticks:
            info = {}
            cex = bmc_mod.fifo_random_search(pa, pb, opt.mode, opt.obs_recv, 8, ticks, opt.seed ^ ticks,
                                             budget=opt.deep_sim_budget / len(opt.deep_sim_ticks), info=info)
            deep.append({"ticks": ticks, "runs": info.get("runs_done")})
            if cex is not None:
                break
        out["times"]["deep_sim"] = round(time.time() - t, 3)
        out["deep_sim"] = deep
        if cex is not None:
            out["found_by"] = "deep-sim"
            return _confirm(pa, pb, a_path, b_path, cex, opt, out)

    # 4. 逐步展开找差异
    depth = opt.bmc_depth
    if pr.verdict == "SIM_DIFF":
        depth = max(depth, pr.sim_diff["step"] + 1)
    t = time.time()
    br = bmc_mod.bmc(pa, pb, BmcOptions(mode=opt.mode, obs_recv=opt.obs_recv, depth=depth,
                                        budget=opt.bmc_budget, query_timeout=max(opt.query_timeout, 60.0)))
    out["times"]["bmc"] = round(time.time() - t, 3)
    out["bmc"] = {"depth_done": br["depth_done"], "reason": br["reason"]}
    if br["cex"] is not None:
        out["found_by"] = "bmc"
        return _confirm(pa, pb, a_path, b_path, br["cex"], opt, out)
    if pr.verdict == "SIM_DIFF":
        # 只在"数据可以中途才到"的环境下才有的差异：官方解释器的预装队列重放不了
        d = pr.sim_diff
        chans = pa.proc.channels
        free_inputs = [{ch: [to_xls_text(chans[ch].type, v), vld] for ch, (v, vld) in step.items()}
                       for step in d["inputs"]]
        cex = bmc_mod._cex(pa, pb, opt.mode, opt.obs_recv, d["step"], [d["what"]], {}, "free-sim", chans,
                           free_inputs)
        fr = bmc_mod.free_replay(pa, pb, cex)
        if fr is None:
            raise RuntimeError("内部错误：随机模拟发现的差异重现不了")
        out.update(verdict="DIFFERENT", cex=cex, found_by="free-sim", confirmed_official=None,
                   replay={"free_first_diff": fr},
                   reason="只在数据中途才到达的环境下出现，官方解释器的预装队列无法重放")
        return

    # 5. 第二轮证明：没找到差异、第一轮也没证出来，换第二轮的设置（见 prove.prove 的说明）再证一次
    if opt.second_round:
        t = time.time()
        pr2 = run_prove(opt.lemmas, second=True)
        out["times"]["prove2"] = round(time.time() - t, 3)
        out["second_round"] = {"first_reason": pr.reason, "verdict": pr2.verdict}
        if pr2.verdict == "EQUIVALENT":
            out["first_prove_stats"] = out["prove_stats"]
            out["prove_stats"] = pr2.stats
            accept(pr2, "2")
            if out.get("verdict") == "EQUIVALENT":
                return
            out["reason"] = f"{pr.reason}；第二轮：{out.get('reason')}"
            return
        out["second_round"]["reason"] = pr2.reason
        out["prove2_stats"] = pr2.stats
        reason = f"{pr.reason}；第二轮：{pr2.reason}"
        # 6. 第三轮：再加上状态之间的算术关系（见 prove.prove_third）。前两轮能定的题走不到这里。
        if opt.third_round:
            t = time.time()
            pr3 = run_prove(opt.lemmas, third=True)
            out["times"]["prove3"] = round(time.time() - t, 3)
            out["third_round"] = {"verdict": pr3.verdict}
            if pr3.verdict == "EQUIVALENT":
                out["first_prove_stats"] = out["prove_stats"]
                out["prove_stats"] = pr3.stats
                accept(pr3, "3")
                if out.get("verdict") == "EQUIVALENT":
                    return
                out["reason"] = f"{reason}；第三轮：{out.get('reason')}"
                return
            out["third_round"]["reason"] = pr3.reason
            out["prove3_stats"] = pr3.stats
            reason = f"{reason}；第三轮：{pr3.reason}"
        out.update(verdict="UNKNOWN", reason=reason)
        return
    out.update(verdict="UNKNOWN", reason=pr.reason)


def _analyze_net(ta: str, tb: str, opt: Options, out: Dict[str, Any]):
    """多 proc 的包（见 net.py）：展开、两边对齐、拆成一对对单 proc，每一对走完整的单 proc 流程。
    每一对都判等价、证书两个求解器都确认、不会多次收发也证明了，整个网络才判等价，并写出网络证书。
    有一对证不出来或判不同，整个网络就是 UNKNOWN：单独一对不同不说明网络对外一定不同
    （别的实例可能从不给它那样的输入），这里不下"不同"的结论。"""
    import tempfile
    from . import net
    if not opt.obs_recv:
        out.update(verdict="UNSUPPORTED", reason="多 proc 的包必须比较「收没收走」，不能用 --no-recv")
        return
    try:
        pairs, info = net.align(ta, tb)
    except net.NetError as e:
        out.update(verdict="UNKNOWN", reason=f"两边的 proc 网络对不上：{e}", network={"aligned": False})
        return
    subs, certs, bad = [], [], []
    # 先证大的：网络里只要有一对证不出来整个就是 UNKNOWN，大的最可能证不出来，碰到就不再往下证
    order = sorted(range(len(pairs)), key=lambda k: -(len(pairs[k].a_text) + len(pairs[k].b_text)))
    skipped = 0
    with tempfile.TemporaryDirectory(prefix="viaproc-net-") as tmp:
        for k in order:
            pr = pairs[k]
            if bad and opt.net_stop_at_first:
                skipped += 1
                continue
            d = Path(tmp) / f"p{k}"
            d.mkdir()
            (d / "a.ir").write_text(pr.a_text)
            (d / "b.ir").write_text(pr.b_text)
            r = analyze(str(d / "a.ir"), str(d / "b.ir"), opt)
            sub = {"proc_a": pr.proc_a, "proc_b": pr.proc_b, "instances": ["/".join(x) for x in pr.paths],
                   "verdict": r["verdict"], "reason": r.get("reason"), "check_level": r.get("check_level"),
                   "conflict_free": r.get("conflict_free"), "times": r.get("times"),
                   "cert_format": (r.get("cert") or {}).get("format"),
                   "size": r.get("size")}
            subs.append(sub)
            if (r["verdict"] == "EQUIVALENT" and r.get("check_level") == "all"
                    and r.get("conflict_free") is True):
                certs.append((k, r["cert"]))
            else:
                bad.append(f"{pr.proc_a}（{len(pr.paths)} 个实例）: {r['verdict']} {r.get('reason') or ''}".strip())
    out["network"] = dict(info, aligned=True, pairs=subs, not_attempted=skipped)
    if bad:
        out.update(verdict="UNKNOWN", reason="有实例 proc 没证出来（单独一对不同不说明网络对外不同）："
                   + "；".join(bad[:3]) + (f"；之后的 {skipped} 对没再证" if skipped else ""))
        return
    names = [f"certs/p{k}.json" for k in range(len(pairs))]
    out["net_cert"] = net.net_record(ta, tb, pairs, opt.mode, names)
    out["net_pair_certs"] = {names[k]: c for k, c in certs}
    out["verdict"] = "EQUIVALENT"
    out["conflict_free"] = True
    out["check_level"] = "all"
