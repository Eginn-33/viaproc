"""7.6 节的篡改测试：用当前仓库代码现生成一条通过复查的链，再分别改坏五处，每处都跑 check-steps。

用法（在工作目录里）: python tamper_chain.py <配对目录> <临时目录>
每一种改法都从原链重新拷一份再改，互不影响。输出每次 check-steps 的退出码和最后一行。
"""
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

PY = sys.executable
pair = Path(sys.argv[1])
work = Path(sys.argv[2])
raw, optp = pair / "raw.ir", pair / "opt.ir"
src = work / "chain"


def cli(*args, timeout=3600):
    t0 = time.time()
    p = subprocess.run([PY, "-m", "viaproc", *args], capture_output=True, text=True, timeout=timeout)
    lines = (p.stdout.strip().splitlines() or [""])
    err = (p.stderr.strip().splitlines() or [""])[-1][:200]
    return p.returncode, lines[-1][:300], err, round(time.time() - t0, 1)


def check(d, with_ends=True):
    a = ["check-steps", str(d)]
    if with_ends:
        a += ["--raw", str(raw), "--opt", str(optp)]
    return cli(*a)


def fresh(name):
    d = work / name
    if d.exists():
        shutil.rmtree(d)
    shutil.copytree(src, d)
    return d, json.loads((d / "steps.json").read_text())


def show(label, r):
    rc, last, err, secs = r
    verdict = "通过" if rc == 0 else "被拒"
    print(f"{label}: 退出码 {rc}（{verdict}），{secs}s | {last}" + (f" | stderr: {err}" if err and rc not in (0, 1, 2) else ""), flush=True)
    return rc


print(f"##### 配对 {pair.name}", flush=True)
if work.exists():
    shutil.rmtree(work)
work.mkdir(parents=True)
r = cli("steps", str(raw), "-o", str(src), "--expect", str(optp), "--step-budget", "60")
print(f"steps: 退出码 {r[0]}，{r[3]}s | {r[1]}", flush=True)
S0 = json.loads((src / "steps.json").read_text())
print(f"链: 不同的 IR {len(S0['chain'])} 份，步数 {len(S0['steps'])}，结论 {S0['verdict']}，复查级别 {S0.get('check_level')}", flush=True)
if S0["verdict"] != "EQUIVALENT" or len(S0["steps"]) < 3:
    print("这条链不适合做篡改测试（没全证出或步数少于 3）")
    sys.exit(3)
rc0 = show("0 原样（应通过）", check(src))
res = {}

# 1. 改一份中间 IR 的内容，不动记录的指纹
d, S = fresh("t1")
k = len(S["chain"]) // 2
f = d / S["chain"][k]["file"]
f.write_text(f.read_text() + "\n// x\n")
res[1] = show(f"1 改中间 IR（第 {k} 份）", check(d))

# 2. 改中间 IR，并把 steps.json 里记的指纹改成新内容的指纹
d, S = fresh("t2")
k = len(S["chain"]) // 2
f = d / S["chain"][k]["file"]
t = f.read_text() + "\n// x\n"
f.write_text(t)
S["chain"][k]["sha256"] = hashlib.sha256(t.encode()).hexdigest()
(d / "steps.json").write_text(json.dumps(S))
res[2] = show(f"2 改中间 IR（第 {k} 份）并同步改指纹", check(d))

# 3. 把一步的证书换成另一步的
d, S = fresh("t3")
a, b = S["steps"][0]["dir"], S["steps"][1]["dir"]
shutil.copy(d / b / "cert.json", d / a / "cert.json")
res[3] = show("3 第 1 步的证书换成第 2 步的", check(d))

# 4. 删掉中间一步的记录
d, S = fresh("t4")
j = len(S["steps"]) // 2
del S["steps"][j]
(d / "steps.json").write_text(json.dumps(S))
res[4] = show(f"4 删掉第 {j + 1} 步的记录", check(d))

# 5. 往证书里塞一条假关系：把一个状态分量的对应关系改成"恒等于某常数"。
#    常数取 0 和全 1 各做一次——两个说法不可能同时为真，所以至少有一个确实是假的。
def edit_cert(name, const_of):
    d, S = fresh(name)
    for s in S["steps"]:
        cp = d / s["dir"] / "cert.json"
        c = json.loads(cp.read_text())
        for ent in c["map"]:
            if ent["pieces"] and ent["pieces"][0][0] == "v":
                w = ent["width"]
                ent["pieces"] = [["c", w, const_of(w)]]
                cp.write_text(json.dumps(c))
                return d, s["index"], w
    return d, None, None


d, idx, w = edit_cert("t5a", lambda w: 0)
if idx is None:
    print("5 没找到可改的映射项")
    res[5] = -1
else:
    ra = show(f"5a 第 {idx} 步证书里把一个 {w} 位分量改成恒为 0", check(d))
    d, idx, w = edit_cert("t5b", lambda w: (1 << w) - 1)
    rb = show(f"5b 第 {idx} 步证书里把同一个 {w} 位分量改成恒为全 1", check(d))
    res[5] = 1 if (ra != 0 and rb != 0) else 0
    res["5a"], res["5b"] = ra, rb

ok = rc0 == 0 and all(res[i] != 0 for i in (1, 2, 3, 4)) and res[5] == 1
print(f"小结 {pair.name}: 原样{'通过' if rc0 == 0 else '没通过'}；五种改法" + ("全部被拒" if ok else f"结果异常 {res}"), flush=True)
shutil.rmtree(work)
sys.exit(0 if ok else 1)
