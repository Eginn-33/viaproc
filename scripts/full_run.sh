#!/usr/bin/env bash
# 正式全量跑表。在工作目录里跑（目录下要有 corpus/ corpus_split/ corpus_var/ 和 xls/）:
#   bash <仓库>/scripts/full_run.sh [同时跑几个进程，默认 5] [只跑哪些阶段，逗号分隔，默认全部]
# 可以重复执行：已经有记录的配对会跳过，中途断了接着跑就行。
# 产出: results/<语料名>/{pairs*.jsonl, mutants*.jsonl, pairs/, mutants/, logs/}，进度记在 logs/full_run.log。
# 阶段（按这个顺序）:
#   hunt      三份语料各跑一遍（忽略断言，带官方有限步对照 N=1..64）
#   strict    原始 IR 里带断言的配对加跑 strict（只对 corpus 和 corpus_split）
#   mutants   corpus 和 corpus_split 各造负例（每对 5 个）
#   difftest  变体语料对拍（本工具的语义 vs 官方解释器）
#
# 内存：少数大设计（AES、霍夫曼解码器等）一对就要占 2 GB 以上，官方有限步检查在它们上面还要再占 1–3 GB。
# 变体语料里同一个设计的几个变体名字挨着，分片后会被几个进程同时撞上。所以每个阶段分两段跑：
# 先用 N 个进程跑"小题"，再用 HEAVY_N 个进程（默认 2）跑"大题"。大题的名单从前两份语料已有的记录里取：
# 没判出来的，或总用时超过 HEAVY_SECS 秒（默认 60）的。另外设了 VIAPROC_MIN_FREE_MB，可用内存不够时先等再开下一题。
# 这些只影响先后顺序和同时跑几个，不影响任何一题的结论和计时方式。
# 环境变量 PART=light 只跑小题，PART=heavy 只跑大题（比如先 PART=light 跑完所有阶段，再 PART=heavy 补大题）。
# 环境变量 HEAVY_LIST=<文件>：大题名单固定用这个文件里的（逗号分隔的一行）。补跑个别配对时会先删掉它们的旧记录，
# 名单若还从记录里现取就会跟着变；第一次取到名单后存成文件，之后一直用它。
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
export PY="${PY:-python3}"
export VIAPROC_MIN_FREE_MB="${VIAPROC_MIN_FREE_MB:-2500}"
N="${1:-5}"
STAGES="${2:-hunt,strict,mutants,difftest}"
BUDGET="${BUDGET:-300}"
HEAVY_N="${HEAVY_N:-2}"
HEAVY_SECS="${HEAVY_SECS:-60}"
PART="${PART:-all}"          # all / light（只跑小题）/ heavy（只跑大题）：想把大题留到最后单独跑时用
mkdir -p logs results
echo $$ > logs/full_run.pid
LOG=logs/full_run.log

say() { echo "[$(date '+%F %T')] $*" | tee -a "$LOG"; }
want() { case ",$STAGES," in *",$1,"*) return 0 ;; *) return 1 ;; esac; }

# 一段：先 NP 个进程分片跑，再用 2 个进程补一遍（有分片中途死掉时把剩下的补上）
run_par() {
  local cmd="$1" corpus="$2" np="$3"; shift 3
  local out="results/$corpus"
  bash "$HERE/scripts/hunt_par.sh" "$cmd" "$corpus" "$out" "$np" "$@" >> "logs/full_run.$cmd.$corpus.log" 2>&1
  bash "$HERE/scripts/hunt_par.sh" "$cmd" "$corpus" "$out" 2 "$@" >> "logs/full_run.$cmd.$corpus.log" 2>&1
}

# 大题名单：前两份语料的 hunt 记录里没判出来的、或总用时超过 HEAVY_SECS 秒的配对名，逗号分隔
heavy_names() {
  "$PY" -c '
import json, sys
from pathlib import Path
limit = float(sys.argv[1])
names = set()
for d in ("results/corpus", "results/corpus_split"):
    for p in sorted(Path(d).glob("pairs*.jsonl")):
        for line in p.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                if r["verdict"] == "UNKNOWN" or r["times"].get("total", 0) > limit:
                    names.add(r["tag"])
print(",".join(sorted(names)))' "$HEAVY_SECS"
}

# 一个阶段：小题 N 个进程，大题 HEAVY_N 个进程。第 3 个参数是 --only 名单（空 = 全部）
stage() {
  local cmd="$1" corpus="$2" only="$3"; shift 3
  local out="results/$corpus"
  local stem=pairs; [ "$cmd" = mutants ] && stem=mutants
  say "开始 $cmd $corpus $*"
  if [ -n "$HEAVY" ]; then
    if [ -n "$only" ]; then
      [ "$PART" != heavy ] && run_par "$cmd" "$corpus" "$N" --only "$only" --exclude "$HEAVY" "$@"
      local both
      both="$("$PY" -c '
import sys
only, heavy = sys.argv[1].split(","), [h for h in sys.argv[2].split(",") if h]
print(",".join(o for o in only if any(h in o for h in heavy)))' "$only" "$HEAVY")"
      [ "$PART" != light ] && [ -n "$both" ] && run_par "$cmd" "$corpus" "$HEAVY_N" --only "$both" "$@"
    else
      [ "$PART" != heavy ] && run_par "$cmd" "$corpus" "$N" --exclude "$HEAVY" "$@"
      say "$cmd $corpus 小题部分：记录 $(cat "$out"/$stem*.jsonl 2>/dev/null | wc -l) 条"
      [ "$PART" != light ] && run_par "$cmd" "$corpus" "$HEAVY_N" --only "$HEAVY" "$@"
    fi
  else
    if [ -n "$only" ]; then run_par "$cmd" "$corpus" "$N" --only "$only" "$@"; else run_par "$cmd" "$corpus" "$N" "$@"; fi
  fi
  say "结束 $cmd $corpus：记录 $(cat "$out"/$stem*.jsonl 2>/dev/null | wc -l) 条"
}

# 原始 IR 里带 assert 的配对名，逗号分隔
with_asserts() {
  grep -lE '= *assert\(' "$1"/*/raw.ir 2>/dev/null | "$PY" -c '
import sys
from pathlib import Path
print(",".join(sorted(Path(l.strip()).parent.name for l in sys.stdin if l.strip())))'
}

say "全量跑表开始：进程数 $N（大题 $HEAVY_N），阶段 $STAGES，范围 $PART，证明时间上限 ${BUDGET}s，python $("$PY" --version 2>&1)"

HEAVY=""
if [ -n "${HEAVY_LIST:-}" ] && [ -s "$HEAVY_LIST" ]; then HEAVY="$(cat "$HEAVY_LIST")"; fi
if want hunt; then
  for c in corpus corpus_split; do
    stage hunt "$c" "" --modes ignore --budget "$BUDGET"
  done
fi
[ -z "$HEAVY" ] && HEAVY="$(heavy_names)"
say "大题名单 $(echo "$HEAVY" | tr ',' '\n' | grep -c .) 个"
if want hunt; then
  stage hunt corpus_var "" --modes ignore --budget "$BUDGET"
fi

if want strict; then
  for c in corpus corpus_split; do
    ONLY="$(with_asserts "$c")"
    if [ -n "$ONLY" ]; then
      say "$c 里带断言的配对 $(echo "$ONLY" | tr ',' '\n' | wc -l) 个，加跑 strict"
      stage hunt "$c" "$ONLY" --modes strict --budget "$BUDGET" --official-depths ""
    else
      say "$c 里没有带断言的配对，不跑 strict"
    fi
  done
fi

if want mutants; then
  for c in corpus corpus_split; do
    stage mutants "$c" "" --per-pair 5 --budget "$BUDGET"
  done
fi

if want difftest && [ "$PART" != heavy ]; then
  say "开始 变体语料对拍"
  bash "$HERE/scripts/run_difftest.sh" corpus_var 3 10 logs/difftest_corpus_var.log >> "$LOG" 2>&1
  say "结束 变体语料对拍"
fi

say "全量跑表结束（阶段 $STAGES，范围 $PART）"
rm -f logs/full_run.pid
