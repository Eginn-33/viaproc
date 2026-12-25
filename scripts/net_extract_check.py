#!/usr/bin/env python3
"""把语料里每个多 proc 包按 net.py 的办法拆成单 proc，交官方 opt_main 解析和校验（不看输出），
确认拆出来的都是合法 IR；再用 ViaProc 的解析器读一遍。

  python scripts/net_extract_check.py [--write 输出目录] [--summary 汇总.json] <语料目录> [<语料目录> ...]

每个多 proc 包的 raw.ir 和 opt.ir 都拆，打印每一份的结果和汇总；有一份官方或本工具不收、或者一个多 proc 包都没找到，
退出码 1。--summary 把汇总的几个数写成文件。
给了 --write 时，两边网络对得上的包，每一对拆出来的单 proc 写成 <输出目录>/<包名>--<proc 名>/{raw.ir,opt.ir}，
可以直接交 scripts/difftest.py 对拍（CORPUS=<输出目录>）。两边的 proc 名不一样时目录名写成 <A 的名>--<B 的名>；
目录名撞了就报错停下，不覆盖。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from viaproc import ir, net  # noqa: E402

XLS = Path(os.environ.get("XLS_DIR", "xls"))


def main():
    total = bad = 0
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", type=Path)
    ap.add_argument("--summary", type=Path)
    ap.add_argument("corpora", nargs="+")
    args = ap.parse_args()
    write, packages = args.write, 0
    if write is not None:
        write.mkdir(parents=True, exist_ok=True)
    index, names = [], set()                      # difftest.py 按 index 找文件
    for corpus in args.corpora:
        if write is not None:
            for d in sorted(Path(corpus).iterdir()):
                if not ((d / "raw.ir").exists() and (d / "opt.ir").exists()):
                    continue
                ta, tb = (d / "raw.ir").read_text(), (d / "opt.ir").read_text()
                if not (net.is_network(ta) and net.is_network(tb)):
                    continue
                try:
                    pairs, _ = net.align(ta, tb)
                except net.NetError:
                    continue
                for pr in pairs:
                    o = write / (f"{d.name}--{pr.proc_a}" + ("" if pr.proc_a == pr.proc_b else f"--{pr.proc_b}"))
                    if o.name in names:
                        sys.exit(f"目录名撞了: {o.name}")
                    names.add(o.name)
                    o.mkdir(exist_ok=True)
                    (o / "raw.ir").write_text(pr.a_text)
                    (o / "opt.ir").write_text(pr.b_text)
                    index.append({"tag": o.name, "opt_rc": 0, "raw": {"procs": 1}})
        for d in sorted(Path(corpus).iterdir()):
            for f in ("raw.ir", "opt.ir"):
                p = d / f
                if not p.exists():
                    continue
                text = p.read_text()
                if not net.is_network(text):
                    continue
                packages += 1
                pkg = net.parse(text)
                insts, _ = net.elaborate(pkg)
                for name in sorted({x.proc for x in insts}):
                    t = net.extract(pkg, name)
                    total += 1
                    with tempfile.NamedTemporaryFile("w", suffix=".ir", delete=False) as fh:
                        fh.write(t)
                    try:
                        r = subprocess.run([str(XLS / "opt_main"), fh.name], capture_output=True, text=True,
                                           timeout=300)
                        ok = r.returncode == 0
                        why = (r.stderr.strip().splitlines() or [""])[-1][:160]
                    finally:
                        os.unlink(fh.name)
                    try:
                        ir.parse_package(t)
                        ours = "ok"
                    except Exception as e:  # noqa
                        ours = f"{type(e).__name__}: {e}"[:120]
                        ok = False
                    if not ok:
                        bad += 1
                    print(f"{'OK ' if ok else 'BAD'} {d.name[:60]:60s} {f} {name[:50]:50s} {'' if ok else why} {'' if ours == 'ok' else ours}",
                          flush=True)
    if write is not None:
        (write / "index.json").write_text(json.dumps(index, indent=1) + "\n")
    print(f"多 proc 的 IR {packages} 份，拆出来 {total} 份单 proc IR，"
          f"官方 opt_main 和本工具的解析器都接受 {total - bad} 份，不接受 {bad} 份")
    if args.summary:
        args.summary.write_text(json.dumps({"corpora": args.corpora, "network_ir_files": packages, "split_out": total,
                                            "accepted": total - bad, "rejected": bad}, indent=1) + "\n")
    if not total:
        print("一个多 proc 的包都没找到：语料目录不对？")
    sys.exit(1 if bad or not total else 0)


if __name__ == "__main__":
    main()
