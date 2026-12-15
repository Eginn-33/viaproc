#!/usr/bin/env bash
# 一次建好三份语料：官方示例和模块、拆成单 proc 的、官方优化开关的变体。
# 在工作目录里跑（目录下要有 xls/ 和 src/，或设 XLS_DIR、XLS_SRC）: bash scripts/build_all.sh
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${PY:-python3}"
echo "=== corpus"
"$PY" "$HERE/build_corpus.py" corpus | head -n 3
echo "=== corpus_split"
"$PY" "$HERE/split_corpus.py" corpus corpus_split
echo "=== corpus_var"
"$PY" "$HERE/build_variants.py" corpus corpus_split
