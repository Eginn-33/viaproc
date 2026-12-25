#!/usr/bin/env bash
# 建"状态重编码"小语料：bench/arith/<名字>/{a.x,b.x} 是同一个功能的两种写法，状态的编码不同
# （差一个常数、拆成两个计数器、倒着数之类），两边的状态之间只有算术关系、没有逐位的对应。
# 每一边各自用官方 ir_converter_main 转成 IR、再交 opt_main 优化：
#   <输出目录>/<名字>/raw.ir  = a.x 优化后的 IR
#   <输出目录>/<名字>/opt.ir  = b.x 优化后的 IR
# （沿用语料的文件名，方便直接交给 hunt / mutants；这里两份都是优化器的输出，比的是两种写法。）
# 用法（在工作目录里跑，XLS_DIR 默认 xls）： bash scripts/build_arith.sh [输出目录，默认 corpus_arith]
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
XLS="${XLS_DIR:-xls}"
OUT="${1:-corpus_arith}"
mkdir -p "$OUT"
for d in "$HERE"/../bench/arith/*/; do
  n=$(basename "$d")
  mkdir -p "$OUT/$n"
  for s in a b; do
    "$XLS/ir_converter_main" --top=Top "$d/$s.x" > "$OUT/$n/$s.unopt.ir"
    "$XLS/opt_main" "$OUT/$n/$s.unopt.ir" > "$OUT/$n/$s.opt.ir"
  done
  mv "$OUT/$n/a.opt.ir" "$OUT/$n/raw.ir"
  mv "$OUT/$n/b.opt.ir" "$OUT/$n/opt.ir"
  rm -f "$OUT/$n/a.unopt.ir" "$OUT/$n/b.unopt.ir"
  echo "$n"
done
