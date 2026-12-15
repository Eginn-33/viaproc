#!/usr/bin/env bash
# 冒烟测试：各条命令跑一遍（等价、证书复查、改坏证书被拒、不等价、重放、逐优化步验证及其复查）。
# 在工作目录里跑。用法: bash scripts/smoke.sh [配对目录名，默认 examples.custom_schedule--Accumulator]
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
PY="${PY:-python3}"
CORPUS="${CORPUS:-corpus}"
TAG="${1:-examples.custom_schedule--Accumulator}"
OUT="$(mktemp -d)"
A="$CORPUS/$TAG/raw.ir"
B="$CORPUS/$TAG/opt.ir"

echo "=== 1. prove（原始 对 优化后）"
"$PY" -m viaproc prove "$A" "$B" -o "$OUT/eq"
echo "退出码 $?"

echo "=== 2. check（独立复查证书）"
"$PY" -m viaproc check "$A" "$B" "$OUT/eq/cert.json" --dump-smt "$OUT/smt"
echo "退出码 $?"
ls "$OUT/smt"

echo "=== 3. 故意改坏证书，复查器应当拒绝"
"$PY" - "$OUT/eq/cert.json" "$OUT/bad_cert.json" <<'PY'
import json, sys
c = json.load(open(sys.argv[1]))
print("删掉全部", len(c["map"]), "条映射和", len(c["side"]), "条附加约束")
c["map"], c["side"] = [], []
json.dump(c, open(sys.argv[2], "w"))
PY
"$PY" -m viaproc check "$A" "$B" "$OUT/bad_cert.json"
echo "退出码 $?（非 0 表示被拒）"

echo "=== 4. 造改坏的优化后 IR（逐个试，直到 prove 报 DIFFERENT）"
for K in 0 1 2 3 4 5 6 7; do
  "$PY" - "$B" "$OUT/mutant.ir" "$K" <<'PY'
import sys
from viaproc import mutate
ms = mutate.mutants(open(sys.argv[1]).read(), 8, 3)
k = int(sys.argv[3])
if k >= len(ms):
    sys.exit(9)
print(f"改动 {k}:", ms[k].kind, ms[k].desc)
open(sys.argv[2], "w").write(ms[k].text)
PY
  [ $? -eq 9 ] && break
  rm -rf "$OUT/neq"
  "$PY" -m viaproc prove "$A" "$OUT/mutant.ir" -o "$OUT/neq"
  RC=$?
  echo "退出码 $RC"
  [ $RC -eq 1 ] && break
done

echo "=== 5. replay（官方解释器重放反例）"
if [ -f "$OUT/neq/cex.json" ]; then
  "$PY" -m viaproc replay "$A" "$OUT/mutant.ir" "$OUT/neq/cex.json"
  echo "退出码 $?"
else
  echo "没有 cex.json"
fi

echo "=== 6. steps（逐优化步验证）、check-steps（独立复查整条链）、改坏一份中间 IR 后应当被拒"
STAG="${STEPS_TAG:-examples.proc_iota--producer}"
"$PY" -m viaproc steps "$CORPUS/$STAG/raw.ir" -o "$OUT/steps" --expect "$CORPUS/$STAG/opt.ir" --step-budget 30
echo "退出码 $?"
"$PY" -m viaproc check-steps "$OUT/steps" --raw "$CORPUS/$STAG/raw.ir" --opt "$CORPUS/$STAG/opt.ir"
echo "退出码 $?"
MID="$(ls "$OUT"/steps/ir/*.ir | sed -n 2p)"
echo "// x" >> "$MID"
"$PY" -m viaproc check-steps "$OUT/steps"
echo "退出码 $?（非 0 表示被拒）"
rm -rf "$OUT"
