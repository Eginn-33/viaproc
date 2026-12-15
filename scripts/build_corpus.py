#!/usr/bin/env python3
"""建语料：XLS 源码里的 proc -> 未优化 IR -> opt_main 优化后 IR。

在工作目录里跑。工作目录下要有 xls/（官方发布的工具包）和 src/（同一版本的 XLS 源码），
或者用环境变量 XLS_DIR、XLS_SRC 指过去：
  python scripts/build_corpus.py [输出目录，默认 corpus]
输出 <输出目录>/<上游路径>--<proc 名>/{raw.ir,opt.ir,meta.json}，以及 <输出目录>/index.json。
转换工具在源码根目录下用相对路径调用，所以 IR 里记的源文件路径都是 xls/... 这种上游相对路径。
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

XLS = Path(os.environ.get("XLS_DIR", "xls")).resolve()
SRC = Path(os.environ.get("XLS_SRC", "src")).resolve()
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "corpus").resolve()
STDLIB = "xls/dslx/stdlib"          # 相对源码根目录
SCAN_DIRS = ["xls/examples", "xls/modules", "xls/dslx/tests", "xls/dslx/stdlib"]

PROC_RE = re.compile(r"^\s*(?:pub\s+)?proc\s+(\w+)\s*(<[^{]*)?\{", re.M)


def run(cmd, timeout=120, cwd=None):
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return p.returncode, p.stdout, p.stderr, time.time() - t0
    except subprocess.TimeoutExpired:
        return -9, "", "TIMEOUT", time.time() - t0


def tag_of(rel: Path, name: str) -> str:
    """xls/modules/zstd/ram_demux.x + RamDemux -> modules.zstd.ram_demux--RamDemux"""
    parts = rel.with_suffix("").parts
    if parts and parts[0] == "xls":
        parts = parts[1:]
    return ".".join(parts) + "--" + name


def find_procs(path: Path):
    text = path.read_text(errors="replace")
    out = []
    for m in PROC_RE.finditer(text):
        name, parametric = m.group(1), m.group(2)
        if parametric:
            continue
        # 跳过测试 proc：前面紧跟 #[test_proc...]
        head = text[max(0, m.start() - 200):m.start()]
        last_attr = head.rstrip().splitlines()[-1] if head.strip() else ""
        if "test_proc" in last_attr:
            continue
        out.append(name)
    return out


def count(ir_text: str):
    return {
        "procs": len(re.findall(r"^(?:top\s+)?proc\s", ir_text, re.M)),
        "fns": len(re.findall(r"^(?:top\s+)?fn\s", ir_text, re.M)),
        "lines": ir_text.count("\n"),
        "state_elems": len(re.findall(r"\bstate_read\(", ir_text)),
        "receives": len(re.findall(r"\breceive\(", ir_text)),
        "sends": len(re.findall(r"\bsend\(", ir_text)),
        "asserts": len(re.findall(r"\bassert\(", ir_text)),
        "proc_instantiations": len(re.findall(r"\bproc_instantiation\b", ir_text)),
    }


def main():
    OUT.mkdir(exist_ok=True)
    index = []
    files = []
    for d in SCAN_DIRS:
        files += sorted((SRC / d).rglob("*.x"))
    for f in files:
        try:
            procs = find_procs(f)
        except Exception:  # noqa
            continue
        for name in procs:
            rel = f.relative_to(SRC)
            tag = tag_of(rel, name)
            d = OUT / tag
            d.mkdir(exist_ok=True)
            raw, opt = d / "raw.ir", d / "opt.ir"
            meta = {"tag": tag, "file": rel.as_posix(), "proc": name}
            rc, so, se, dt = run([
                str(XLS / "ir_converter_main"), f"--top={name}",
                f"--dslx_stdlib_path={STDLIB}", "--dslx_path=.",
                "--warnings_as_errors=false", rel.as_posix()], cwd=SRC)
            meta["convert_rc"], meta["convert_s"] = rc, round(dt, 2)
            if rc != 0:
                meta["convert_err"] = se.strip().splitlines()[-1][:300] if se.strip() else ""
                index.append(meta)
                continue
            raw.write_text(so)
            meta["raw"] = count(so)
            m = re.search(r"^top\s+proc\s+(\w+)", so, re.M)
            meta["ir_top"] = m.group(1) if m else None
            rc, so2, se, dt = run([str(XLS / "opt_main"), "raw.ir"], cwd=d)
            meta["opt_rc"], meta["opt_s"] = rc, round(dt, 2)
            if rc != 0:
                meta["opt_err"] = se.strip().splitlines()[-1][:300] if se.strip() else ""
                index.append(meta)
                continue
            opt.write_text(so2)
            meta["opt"] = count(so2)
            m = re.search(r"^top\s+proc\s+(\w+)", so2, re.M)
            meta["opt_top"] = m.group(1) if m else None
            (d / "meta.json").write_text(json.dumps(meta, indent=1))
            index.append(meta)
    (OUT / "index.json").write_text(json.dumps(index, indent=1))
    ok = [m for m in index if m.get("opt_rc") == 0]
    single = [m for m in ok if m["raw"]["procs"] == 1]
    print(f"候选 proc: {len(index)}  转换并优化成功: {len(ok)}  其中单 proc 包: {len(single)}")
    print(f"转换失败: {sum(1 for m in index if m.get('convert_rc') not in (0, None))}"
          f"  优化失败: {sum(1 for m in index if m.get('convert_rc') == 0 and m.get('opt_rc') != 0)}")
    stateful = [m for m in single if m["raw"]["state_elems"] > 0]
    print(f"单 proc 且有状态: {len(stateful)}")
    for m in single[:400]:
        r, o = m["raw"], m["opt"]
        print(f"  {m['tag'][:58]:58s} 行 {r['lines']:5d}->{o['lines']:5d} 状态 {r['state_elems']:2d}->{o['state_elems']:2d} "
              f"收 {r['receives']} 发 {r['sends']} 断言 {r['asserts']}->{o['asserts']}")


if __name__ == "__main__":
    sys.exit(main())
