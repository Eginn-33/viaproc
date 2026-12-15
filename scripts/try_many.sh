#!/usr/bin/env bash
# 开发用：对若干个配对（名字过滤，逗号分隔）逐个试跑 prove + check。在工作目录里跑。
# 用法: try_many.sh 过滤1,过滤2,... [mode] [时间上限秒] [lemmas: auto/on/off] [日志文件]
# 换语料目录：CORPUS=corpus_split try_many.sh ...
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${PY:-python3}"
FILTERS="${1:?要给名字过滤}"
MODE="${2:-ignore}"
BUDGET="${3:-240}"
LEMMAS="${4:-auto}"
LOG="${5:-try_many.log}"
: > "$LOG"
IFS=',' read -ra ARR <<< "$FILTERS"
for t in "${ARR[@]}"; do
  timeout $((BUDGET * 4 + 300)) "$PY" "$HERE/try_prove.py" "$t" "$MODE" "$BUDGET" 1 "$LEMMAS" 2>&1 \
    | grep -v '^$' | grep -v '^汇总' | cut -c1-1200 >> "$LOG"
done
cat "$LOG"
