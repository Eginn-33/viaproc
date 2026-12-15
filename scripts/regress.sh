#!/usr/bin/env bash
# 回归：冒烟、两份语料对拍、几道回归题、深层负例演示。在工作目录里跑，日志写到 logs/。
# 用法: bash scripts/regress.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p logs
echo "=== 冒烟"
bash "$HERE/smoke.sh" > logs/smoke.log 2>&1
grep -E '^(EQUIVALENT|DIFFERENT|UNKNOWN|CERTIFIED|REJECTED|CONFIRMED)' logs/smoke.log | tr '\n' ' '; echo
echo "=== 对拍 corpus"
bash "$HERE/run_difftest.sh" corpus 4 10 logs/difftest_corpus.log
echo "=== 对拍 corpus_split"
bash "$HERE/run_difftest.sh" corpus_split 3 10 logs/difftest_corpus_split.log
echo "=== 回归题"
bash "$HERE/try_many.sh" "examples.custom_schedule--Accumulator,modules.ml.ws_matmul--ws_pe_fwd,modules.ml.ws_matmul--ws_pe_top,examples.memory_proc--Memory" ignore 240 auto logs/regress_prove.log | cut -c1-200
echo "=== 深层负例演示"
bash "$HERE/deep_demo.sh" deep_demo > logs/deep_demo.log 2>&1
cat logs/deep_demo.log
