#!/usr/bin/env bash
# 演示"有限步检查看不出、要跑两千多步才暴露"的差异：
# 取官方示例 delay.x 里的 DelayInternal（延迟线，内部地址计数器数到头再绕回 0），
# 把优化后 IR 里"绕回时写入的值"从 0 改成 1（人为造的错，不是 XLS 的问题），然后：
#   1) 官方 check_ir_equivalence_main 在 N=1..4096 各跑一遍（每次最多等 300 秒）；
#   2) 本工具 prove（原始 IR 对 改过的 IR）；
#   3) 本工具 replay（官方解释器重放）。
# 在工作目录里跑。用法: deep_demo.sh [输出目录，默认 deep_demo]
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
PY="${PY:-python3}"
XLS="${XLS_DIR:-xls}"
PAIR="${PAIR:-corpus_split/examples.delay--__delay__DelayInternal__10_32_2047_64_1023_3_next}"
OUT="${1:-deep_demo}"
mkdir -p "$OUT"
sed 's/^\(  literal\.170: bits\[10\] = literal(value=\)0,/\11,/' "$PAIR/opt.ir" > "$OUT/mutant.ir"
echo "=== 改动"
diff "$PAIR/opt.ir" "$OUT/mutant.ir"
echo "=== 1. 官方有限步检查（原始 IR 对 改过的 IR）"
for N in 1 2 4 8 16 32 64 128 256 512 1024 2048 4096; do
  S=$(date +%s.%N)
  R=$(timeout 300 "$XLS/check_ir_equivalence_main" "$PAIR/raw.ir" "$OUT/mutant.ir" --activation_count=$N 2>&1 | tail -n 1 | cut -c1-80)
  E=$(date +%s.%N)
  echo "N=$N  ${R:-（300 秒内没出结果）}  $(echo "$E - $S" | bc)s"
  [ -z "$R" ] && break
done
echo "=== 2. viaproc prove"
"$PY" -m viaproc prove "$PAIR/raw.ir" "$OUT/mutant.ir" -o "$OUT/res" "${@:2}"
echo "退出码 $?"
echo "=== 3. viaproc replay（官方解释器）"
"$PY" -m viaproc replay "$PAIR/raw.ir" "$OUT/mutant.ir" "$OUT/res/cex.json" | tail -n 12 | cut -c1-300
echo "退出码 $?"
