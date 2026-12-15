#!/usr/bin/env bash
# 几个进程同时跑 hunt 或 mutants（分片），全部结束才返回。在工作目录里跑。
# 用法: hunt_par.sh <hunt|mutants> <语料目录> <输出目录> <进程数> [其余参数原样传给 viaproc]
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
PY="${PY:-python3}"
CMD="${1:?}"; CORPUS="${2:?}"; OUT="${3:?}"; N="${4:?}"; shift 4
mkdir -p "$OUT/logs"
pids=()
for ((i = 0; i < N; i++)); do
  "$PY" -m viaproc "$CMD" "$CORPUS" -o "$OUT" --shard "$i/$N" "$@" \
    > "$OUT/logs/$CMD.shard$i.log" 2>&1 &
  pids+=($!)
done
echo "${pids[@]}" > "$OUT/logs/$CMD.pids"
wait
echo "全部结束"
tail -n 3 "$OUT"/logs/"$CMD".shard*.log
