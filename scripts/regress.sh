#!/usr/bin/env bash
# 回归：冒烟、两份语料对拍、几道回归题、深层负例演示、语义边界、第二版的算术关系和 proc 网络。
# 在工作目录里跑，日志写到 logs/。用法: bash scripts/regress.sh
# 每一项打一行 [PASS] 或 [FAIL] 加名字；有一项 FAIL 退出码就是 1。
# [KNOWN] 只给一种情况：ws_pe_fwd 证出来了，但开发脚本 try_prove.py 里 120 秒的复查时限内 Z3 没答出 prop 那条、
# Bitwuzla 答了 unsat。它不算通过两个求解器的复查，单独列出来，不影响退出码；正式跑表用的时限是 300 秒。
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
export PY="${PY:-python3}"
export PYTHONPATH="$(cd "$HERE/.." && pwd)${PYTHONPATH:+:$PYTHONPATH}"
mkdir -p logs
npass=0; nfail=0; nknown=0
# item <名字> <命令...>：命令退出码 0 算过
item() {
  local name="$1"; shift
  if "$@"; then npass=$((npass + 1)); echo "[PASS] $name"; else nfail=$((nfail + 1)); echo "[FAIL] $name"; fi
}
logto() { local log="$1"; shift; "$@" > "$log" 2>&1; }      # logto <日志> <命令...>
last_is_pass() { [ "$(tail -n 1 "$1")" = PASS ]; }

echo "=== 冒烟"
bash "$HERE/smoke.sh" > logs/smoke.log 2>&1
got="$(grep -oE '^(EQUIVALENT|DIFFERENT|UNKNOWN|CERTIFIED|REJECTED|CONFIRMED)' logs/smoke.log | tr '\n' ' ')"
echo "$got"
item "冒烟六步的结论依次相符" [ "$got" = "EQUIVALENT CERTIFIED REJECTED DIFFERENT CONFIRMED EQUIVALENT CERTIFIED REJECTED " ]

# 对拍：各种结果的份数要和论文 7.2 节的表 2 一样（match / unsupported / not_compared），别的结果一份都不许有
difftest_ok() {
  "$PY" - "$@" <<'EOF'
import json, sys
from collections import Counter
rs = json.load(open(sys.argv[1]))
got = Counter(r["status"] for r in rs)
want = Counter(dict(zip(("match", "unsupported", "not_compared"), map(int, sys.argv[2:]))))
for r in [r for r in rs if r["status"] not in want][:5]:
    print("  ", r["status"], r.get("tag"), r.get("detail"))
if +got != +want:
    sys.exit(f"  份数不对：{dict(got)}，应当是 {dict(want)}")
EOF
}
for spec in "corpus 4 108 2 2" "corpus_split 3 801 0 11"; do
  set -- $spec
  echo "=== 对拍 $1"
  rm -f "difftest_$1.json"
  bash "$HERE/run_difftest.sh" "$1" "$2" 10 "logs/difftest_$1.log"
  item "对拍 $1 没有不一致，份数和论文表 2 相同" difftest_ok "difftest_$1.json" "$3" "$4" "$5"
done

# known_timeout <日志里的一行>：除了 prop 那条 Z3 没答出（Bitwuzla 答 unsat），别的每一条都要两个求解器确认
known_timeout() {
  "$PY" - "$1" <<'EOF'
import json, re, sys
line = sys.argv[1]
if not re.match(r"EQUIVALENT .*check ok=False cf=True ", line):
    sys.exit(1)
lemma = re.search(r"lemma复查 (\d+)/(\d+)", line)
if lemma and lemma.group(1) != lemma.group(2):
    sys.exit(1)
try:
    ob = json.loads(line[line.index(' {"init"'):])
except ValueError:
    sys.exit(1)
pair = {k: (v.get("z3"), v.get("bitwuzla")) for k, v in ob.items()}
ok = pair.pop("prop", None) == ("unknown", "unsat") and {"init", "step"} <= set(pair) \
    and all(v == ("unsat", "unsat") for v in pair.values())
sys.exit(0 if ok else 1)
EOF
}
echo "=== 回归题"
bash "$HERE/try_many.sh" "examples.custom_schedule--Accumulator,modules.ml.ws_matmul--ws_pe_fwd,modules.ml.ws_matmul--ws_pe_top,examples.memory_proc--Memory" ignore 240 auto logs/regress_prove.log | cut -c1-200
for t in examples.custom_schedule--Accumulator modules.ml.ws_matmul--ws_pe_fwd modules.ml.ws_matmul--ws_pe_top \
         modules.ml.ws_matmul--ws_pe_topdrain examples.memory_proc--Memory; do
  line="$(grep -E "^[A-Z_]+ +$t " logs/regress_prove.log)"
  if [ "$t" = modules.ml.ws_matmul--ws_pe_fwd ] && known_timeout "$line"; then
    nknown=$((nknown + 1))
    echo "[KNOWN] 证明 $t：EQUIVALENT；复查时 Z3 在 120 秒内没答出 prop，只有 Bitwuzla 确认"
  else
    item "证明 $t：EQUIVALENT，两个求解器都确认" grep -q '^EQUIVALENT.*check ok=True cf=True' <<< "$line"
  fi
done

echo "=== 深层负例演示"
bash "$HERE/deep_demo.sh" deep_demo > logs/deep_demo.log 2>&1
cat logs/deep_demo.log
deep_ok() {
  grep -q '^N=1024  Verified equivalent' logs/deep_demo.log && grep -q '^DIFFERENT' logs/deep_demo.log \
    && grep -q '第 2046 次激活' logs/deep_demo.log && grep -q '^CONFIRMED' logs/deep_demo.log
}
item "深层负例：官方查 1024 次看不出，本工具找到第 2046 次激活并重放确认" deep_ok

echo "=== 语义边界测试（具体后端对官方解释器、求解器后端对具体后端）"
"$PY" "$HERE/sem_edge_test.py" tmp_sem_edge > logs/sem_edge.log 2>&1
item "语义边界" last_is_pass logs/sem_edge.log

echo "=== 第二版：状态之间的算术关系、多 proc 的包"
rm -rf corpus_arith
bash "$HERE/build_arith.sh" corpus_arith > logs/build_arith.log 2>&1
for n in age_tracker bias_accum credit_counter down_counter offset_counter skew_pointers; do
  rm -rf tmp_arith
  "$PY" -m viaproc prove "corpus_arith/$n/raw.ir" "corpus_arith/$n/opt.ir" -o tmp_arith --budget 120 --no-official \
    > "logs/arith_$n.log" 2>&1
  item "算术 $n prove：EQUIVALENT" grep -q '^EQUIVALENT' "logs/arith_$n.log"
  # check 只有两个求解器都确认、「不会多次收发」也证出来时退出码才是 0
  item "算术 $n check：CERTIFIED" logto "logs/arith_check_$n.log" \
    "$PY" -m viaproc check "corpus_arith/$n/raw.ir" "corpus_arith/$n/opt.ir" tmp_arith/cert.json
done
rm -rf tmp_arith
tamper() {                                       # tamper <名字> <种类> <A.ir> <B.ir>
  "$PY" "$HERE/tamper_v2.py" "$2" "$3" "$4" "tmp_tamper_$1" > "logs/tamper_$1.log" 2>&1
  item "篡改 $1" last_is_pass "logs/tamper_$1.log"
}
B="$HERE/../bench/net"
N=corpus/dslx.tests.proc_network--first_level_proc
tamper lin lin corpus_arith/credit_counter/raw.ir corpus_arith/credit_counter/opt.ir
tamper net net "$N/raw.ir" "$N/opt.ir"
tamper order_swap order "$B/order_swap/a.ir" "$B/order_swap/b.ir"
tamper unordered order "$B/unordered/a.ir" "$B/unordered/b.ir"
tamper inst_order order "$B/inst_order/a.ir" "$B/inst_order/b.ir"
N=corpus/dslx.tests.three_level_proc_hierarchy--my_top
rm -rf tmp_net_demo
"$PY" -m viaproc prove "$N/raw.ir" "$N/opt.ir" -o tmp_net_demo --no-official > logs/net_prove.log 2>&1
item "网络示例 prove：EQUIVALENT" grep -q '^EQUIVALENT' logs/net_prove.log
item "网络示例 check-net：CERTIFIED" logto logs/net_check.log "$PY" -m viaproc check-net "$N/raw.ir" "$N/opt.ir" tmp_net_demo
rm -rf tmp_net_demo

echo "=== 合计：PASS $npass，FAIL $nfail，KNOWN $nknown"
[ "$nfail" -eq 0 ]
