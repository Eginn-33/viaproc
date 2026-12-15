#!/usr/bin/env bash
# 对拍。在工作目录里跑: bash scripts/run_difftest.sh <语料目录> <组数> <步数> <日志>
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
CORPUS="$1" "${PY:-python3}" "$HERE/scripts/difftest.py" "$2" "$3" > "$4" 2>&1
tail -n 3 "$4"
