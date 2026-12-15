#!/usr/bin/env bash
# 开发用：看某次批量结果里几个配对的 result.json 开头，以及两份 IR 的行数。
# 用法: peek.sh <结果目录> <语料目录> <mode> 标签1 标签2 ...
set -u
RES="$1"; CORPUS="$2"; MODE="$3"; shift 3
for t in "$@"; do
  echo "== $t"
  head -c "${PEEK_BYTES:-2500}" "$RES/pairs/$t/$MODE/result.json"; echo
  wc -l "$CORPUS/$t/raw.ir" "$CORPUS/$t/opt.ir"
done
