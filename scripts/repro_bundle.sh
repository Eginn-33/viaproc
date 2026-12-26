#!/usr/bin/env bash
# 从解包后的整理包复现：核对文件、冒烟、重新出表、重查全部配对证书、重放全部反例、抽样重证、
# 抽几条逐优化步的链重新生成并复查、（可选）重建语料。
#
# 用法: bash repo/scripts/repro_bundle.sh <解包后的顶层目录> [阶段，逗号分隔]
#   阶段默认 manifest,smoke,tables,certs,replay,sample,chains；另有 rebuild（从 XLS 源码重建三份语料并和包里的比较）。
# 需要:
#   XLS_DIR  官方 XLS 发布包的解包目录（版本见 README）；里面还要放进 eval_proc_main（取自 xlsynth v0.65.2，官方发布包不带）
#   PY       装了 z3-solver 和 bitwuzla 的 python，默认 python3
#   XLS_SRC  同版本的 XLS 源码树，只有 rebuild 阶段要
#   JOBS     证书重查同时跑几个进程，默认 2
#   CHAINS   chains 阶段重建哪几条链，空格分隔的 <语料名>:<配对名>；默认三条小的
#            （包里不带链本身，只带每条链的汇总记录 steps*.jsonl，所以链要现生成）
# 做法: 在 <顶层>/work 下建工作目录，语料和结果用符号链接指回包里的文件（包里的文件不改），
#       新产生的东西都在 <顶层>/work/repro_out。每个阶段末尾打印"通过"或"没通过"，全过退出码 0。
set -u
TOP="$(cd "${1:?要给解包后的顶层目录}" && pwd)"
STAGES="${2:-manifest,smoke,tables,certs,replay,sample,chains}"
PY="${PY:-python3}"
JOBS="${JOBS:-2}"
S="$TOP/repo/scripts"
: "${XLS_DIR:?要设 XLS_DIR}"
export XLS_DIR PY PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$TOP/repo${PYTHONPATH:+:$PYTHONPATH}"

W="$TOP/work"
O="$W/repro_out"
mkdir -p "$O"
for d in corpus corpus_split corpus_var; do [ -e "$W/$d" ] || ln -s "$TOP/corpus/$d" "$W/$d"; done
[ -e "$W/results" ] || ln -s "$TOP/evidence/results" "$W/results"
for f in "$TOP"/evidence/difftest_*.json; do [ -e "$W/$(basename "$f")" ] || ln -s "$f" "$W/$(basename "$f")"; done
[ -e "$W/xls" ] || ln -s "$XLS_DIR" "$W/xls"
cd "$W" || exit 1

FAIL=0
want() { case ",$STAGES," in *",$1,"*) return 0;; *) return 1;; esac; }
verdict() { if [ "$2" = 0 ]; then echo "[$1] 通过"; else echo "[$1] 没通过"; FAIL=1; fi; }

if want manifest; then
  echo "=== manifest：每个文件的大小和 SHA-256"
  "$PY" "$S/verify_manifest.py" "$TOP"; verdict manifest $?
fi

if want smoke; then
  echo "=== smoke：冒烟六步 + 深层负例演示"
  bash "$S/smoke.sh" > "$O/smoke.log" 2>&1
  GOT="$(grep -oE '^(EQUIVALENT|DIFFERENT|UNKNOWN|CERTIFIED-BY-ONE|CERTIFIED|REJECTED|NOT CONFIRMED|CONFIRMED)' "$O/smoke.log" | tr '\n' ' ')"
  echo "  $GOT"
  [ "$GOT" = "EQUIVALENT CERTIFIED REJECTED DIFFERENT CONFIRMED EQUIVALENT CERTIFIED REJECTED " ]; R1=$?
  bash "$S/deep_demo.sh" "$O/deep_demo" > "$O/deep_demo.log" 2>&1
  grep -E '^N=(64|1024|2048) ' "$O/deep_demo.log" | cut -c1-60
  grep -E '^  第 [0-9]+ 次激活' "$O/deep_demo.log"
  grep -q '^DIFFERENT' "$O/deep_demo.log" && grep -q '^CONFIRMED' "$O/deep_demo.log"; R2=$?
  verdict smoke $((R1 + R2))
fi

if want tables; then
  echo "=== tables：从包里的原始记录重新出表，和 repo/paper/eval-tables.md 逐字节比较"
  "$PY" "$S/paper_tables.py" "$O/eval-tables.md" package=results/corpus proc=results/corpus_split variant=results/corpus_var > "$O/tables.log" 2>&1
  cmp "$O/eval-tables.md" "$TOP/repo/paper/eval-tables.md" && cmp "$O/eval-tables.json" "$TOP/repo/paper/eval-tables.json"
  verdict tables $?
fi

if want certs; then
  echo "=== certs：全部配对的等价证书用独立复查器重查（$JOBS 个进程）"
  R=0
  for c in corpus corpus_split corpus_var; do
    PIDS=""
    for i in $(seq 0 $((JOBS - 1))); do
      "$PY" "$S/recheck_certs.py" "$c" --shard "$i/$JOBS" --out "$O/$c" >> "$O/certs.log" 2>&1 &
      PIDS="$PIDS $!"
    done
    for p in $PIDS; do wait "$p" || R=1; done
  done
  cat "$O/certs.log"
  echo "  结果行数: $(cat "$O"/corpus*/recheck*.jsonl | wc -l)，其中两个求解器都确认: $(cat "$O"/corpus*/recheck*.jsonl | grep -c '"level": "all"')"
  verdict certs $R
fi

if want replay; then
  echo "=== replay：全部反例在官方解释器上重放"
  R=0
  for c in corpus corpus_split; do
    "$PY" "$S/replay_all.py" "$c" --out "$O/$c" || R=1
  done
  verdict replay $R
fi

if want sample; then
  echo "=== sample：抽样从头重证，证书和包里的逐字比较"
  R=0
  "$PY" "$S/reprove_sample.py" corpus 40 || R=1
  "$PY" "$S/reprove_sample.py" corpus_split 60 || R=1
  "$PY" "$S/reprove_sample.py" corpus_var 60 || R=1
  verdict sample $R
fi

if want chains; then
  echo "=== chains：抽几条逐优化步的链重新生成，用 check-steps 独立复查，并和包里的汇总记录对照"
  CHAINS="${CHAINS:-corpus:examples.memory_proc--Memory corpus:examples.proc_iota--producer corpus_split:modules.zstd.ram_wr_handler--__ram_wr_handler__RamWrRespHandler_0__32_next}"
  # shellcheck disable=SC2086
  "$PY" "$S/rebuild_chains.py" "$O/chains" $CHAINS
  verdict chains $?
fi

if want rebuild; then
  echo "=== rebuild：从 XLS 源码重建三份语料，和包里的逐字节比较"
  : "${XLS_SRC:?rebuild 阶段要设 XLS_SRC}"
  B="$W/rebuild"
  mkdir -p "$B" && cd "$B" || exit 1
  [ -e xls ] || ln -s "$XLS_DIR" xls
  [ -e src ] || ln -s "$XLS_SRC" src
  bash "$S/build_all.sh" > "$O/rebuild.log" 2>&1; R=$?
  for d in corpus corpus_split corpus_var; do
    "$PY" "$S/compare_corpus.py" "$B/$d" "$TOP/corpus/$d" || R=1
  done
  cd "$W" || exit 1
  verdict rebuild $R
fi

if [ "$FAIL" = 0 ]; then echo "全部通过"; else echo "有阶段没通过"; fi
exit $FAIL
