#!/usr/bin/env python3
"""篡改测试（算术关系证书、网络证书）：先现场证一遍拿到原样的证书，再改坏几种，逐个交复查器。
原样的必须通过，改坏的必须全部被拒。

  python scripts/tamper_v2.py lin <A.ir> <B.ir> <临时目录>   # A/B 要能用第三轮（算术关系）证出来
  python scripts/tamper_v2.py net <A.ir> <B.ir> <临时目录>   # A/B 是多 proc 的包，网络里至少两对单 proc
  python scripts/tamper_v2.py order bench/net/order_swap/a.ir bench/net/order_swap/b.ir <临时目录>
      # 两边每个 proc 每次激活的观测都一样、只差通道操作先后的网络（b 在 XLS 里会死锁）：
      # 证明必须不判等价；拿逐对单独证出来的证书硬拼一份网络证书，复查器必须拒收
  python scripts/tamper_v2.py order bench/net/unordered/a.ir bench/net/unordered/b.ir <临时目录>
      # 同上；这一对两边通道操作都没有先后（a 在 XLS 里会死锁、b 不会），先后关系相同但没排成一条线
  python scripts/tamper_v2.py order bench/net/inst_order/a.ir bench/net/inst_order/b.ir <临时目录>
      # 同上；这一对只差两行实例化的先后，非阻塞接收看到的不一样

退出码 0 当且仅当原样的通过、改坏的全部被拒。临时目录由脚本建、跑完删掉。
"""
import copy
import json
import shutil
import sys
from pathlib import Path

sys.setrecursionlimit(100000)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from viaproc import check as check_mod  # noqa: E402
from viaproc import net as net_mod  # noqa: E402
from viaproc.run import Options, analyze  # noqa: E402


def lin_case(a: str, b: str, tmp: Path) -> bool:
    ta, tb = Path(a).read_text(), Path(b).read_text()
    res = analyze(a, b, Options(prove_budget=120, official_replay=False))
    cert = res.get("cert")
    if res["verdict"] != "EQUIVALENT" or not cert or cert["format"] != "viaproc-cert/2":
        print(f"没拿到带算术关系的证书: {res['verdict']} {res.get('reason')}")
        return False
    lins = [i for i, q in enumerate(cert["side"]) if q[0] == "lin"]
    print(f"原样证书: {len(cert['side'])} 条附加约束，其中 lin {len(lins)} 条")

    def verdict(c) -> str:
        try:
            ck = check_mod.check_certificate(ta, tb, c, timeout_s=120)
        except check_mod.CertError as e:
            return f"REJECTED（{str(e)[:60]}）"
        if ck["ok"]:
            return "CERTIFIED"
        return "REJECTED" if ck["refuted"] else "NOT CONFIRMED"

    cases = [("原样", cert)]
    i = lins[0]
    c = copy.deepcopy(cert)
    c["side"][i][3] = (c["side"][i][3] + 1) % (1 << c["side"][i][2])
    cases.append(("lin 的常数加 1", c))
    c = copy.deepcopy(cert)
    c["side"][i][1][0][0] = -c["side"][i][1][0][0]
    cases.append(("lin 第一项系数变号", c))
    c = copy.deepcopy(cert)
    c["side"] = [q for q in c["side"] if q[0] != "lin"]
    c["format"] = "viaproc-cert/1"
    cases.append(("删掉全部 lin", c))
    c = copy.deepcopy(cert)
    c["format"] = "viaproc-cert/1"
    cases.append(("格式号改成 /1", c))
    c = copy.deepcopy(cert)
    c["side"][i][2] = 1
    cases.append(("W 改成 1", c))
    ok = True
    for name, c in cases:
        v = verdict(c)
        good = (v == "CERTIFIED") if name == "原样" else (v != "CERTIFIED")
        ok &= good
        print(f"  {'OK ' if good else 'BAD'} {name:16s} -> {v}")
    return ok


def net_case(a: str, b: str, tmp: Path) -> bool:
    ta, tb = Path(a).read_text(), Path(b).read_text()
    res = analyze(a, b, Options(prove_budget=120, official_replay=False))
    if res["verdict"] != "EQUIVALENT" or not res.get("net_cert"):
        print(f"没拿到网络证书: {res['verdict']} {res.get('reason')}")
        return False
    rec, certs = res["net_cert"], res["net_pair_certs"]
    if len(rec["pairs"]) < 2:
        print("网络里不到两对单 proc，换个例子")
        return False

    def verdict(r, cs) -> str:
        try:
            out = net_mod.check_net(ta, tb, r, lambda rel: cs[rel], timeout_s=120)
        except (net_mod.NetError, KeyError) as e:
            return f"REJECTED（{str(e)[:60]}）"
        return "CERTIFIED" if out["ok"] else "REJECTED"

    cases = [("原样", rec, certs)]
    names = [p["cert"] for p in rec["pairs"]]
    cs = dict(certs)
    cs[names[0]], cs[names[1]] = certs[names[1]], certs[names[0]]
    cases.append(("两对的证书对调", rec, cs))
    r = copy.deepcopy(rec)
    r["pairs"] = r["pairs"][1:]
    cases.append(("删掉一对", r, certs))
    r = copy.deepcopy(rec)
    r["pairs"][0]["instances"] = r["pairs"][0]["instances"] + ["extra"]
    cases.append(("多写一个实例", r, certs))
    r = copy.deepcopy(rec)
    r["pairs"][0]["a_sha256"] = "0" * 64
    cases.append(("改拆出来的指纹", r, certs))
    r = copy.deepcopy(rec)
    r["mode"] = "strict" if r["mode"] != "strict" else "ignore"
    cases.append(("改 mode", r, certs))
    cs = copy.deepcopy(certs)
    cs[names[0]]["obs_recv"] = False
    cases.append(("单 proc 证书不比收没收走", rec, cs))
    ok = True
    for name, r, cs in cases:
        v = verdict(r, cs)
        good = (v == "CERTIFIED") if name == "原样" else (v != "CERTIFIED")
        ok &= good
        print(f"  {'OK ' if good else 'BAD'} {name:20s} -> {v}")
    return ok


def order_case(a: str, b: str, tmp: Path) -> bool:
    import os
    from viaproc import xls
    ta, tb = Path(a).read_text(), Path(b).read_text()
    ok = True
    xls_dir = os.environ.get("XLS_DIR", "xls")
    for tag, p in (("A", a), ("B", b)):
        rc, so, se, _ = xls._run([os.path.join(xls_dir, "eval_proc_main"), p, "--backend=ir_interpreter",
                                  "--ticks=4"], 120)
        msg = "deadlocked" if "deadlock" in (so + se) else (so.strip().splitlines() or [""])[-1][:60]
        print(f"  eval_proc_main {tag}: rc={rc} {msg}")
    res = analyze(a, b, Options(prove_budget=60, official_replay=False))
    good = res["verdict"] != "EQUIVALENT"
    ok &= good
    print(f"  {'OK ' if good else 'BAD'} prove -> {res['verdict']} {(res.get('reason') or '')[:120]}")
    # 绕过对齐，逐对单独证明，硬拼一份网络证书
    pa, pb = net_mod.parse(ta), net_mod.parse(tb)
    ia, _ = net_mod.elaborate(pa)
    names = sorted({x.proc for x in ia})
    pairs, certs = [], {}
    for k, nm in enumerate(names):
        pr = net_mod.Pair(paths=[x.path for x in ia if x.proc == nm], proc_a=nm, proc_b=nm,
                          a_text=net_mod.extract(pa, nm), b_text=net_mod.extract(pb, nm))
        d = tmp / f"p{k}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "a.ir").write_text(pr.a_text)
        (d / "b.ir").write_text(pr.b_text)
        r = analyze(str(d / "a.ir"), str(d / "b.ir"), Options(prove_budget=60, official_replay=False))
        print(f"  单独证 {nm}: {r['verdict']}")
        if r["verdict"] != "EQUIVALENT":
            print("  拼不出网络证书（有一对单独就证不出来），这个负例没起作用")
            return False
        pairs.append(pr)
        certs[f"certs/p{k}.json"] = r["cert"]
    rec = net_mod.net_record(ta, tb, pairs, "ignore", list(certs))
    try:
        out = net_mod.check_net(ta, tb, rec, lambda rel: certs[rel], timeout_s=120)
        v = "CERTIFIED" if out["ok"] else "REJECTED"
    except net_mod.NetError as e:
        v = f"REJECTED（{str(e)[:90]}）"
    good = v != "CERTIFIED"
    ok &= good
    print(f"  {'OK ' if good else 'BAD'} 硬拼的网络证书 -> {v}")
    return ok


def main():
    kind, a, b, tmp = sys.argv[1:5]
    tmp = Path(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        ok = {"lin": lin_case, "net": net_case, "order": order_case}[kind](a, b, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
