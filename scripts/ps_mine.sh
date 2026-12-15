#!/usr/bin/env bash
# 开发用：列出本项目在 WSL 里还在跑的进程（PID、已跑秒数、内存 MB、命令）。
# 用法: ps_mine.sh            只列出
#       ps_mine.sh kill 关键字  把命令行里含"关键字"的那些停掉（按 PID 逐个 kill）
set -u
PAT='[t]ry_prove|[v]iaproc (hunt|mutants)|[t]ry_many|[h]unt_par|[d]ifftest|[s]moke|[p]rof_sim'
if [ "${1:-}" = "kill" ]; then
  KEY="${2:?要给关键字}"
  for pid in $(ps -eo pid,args | grep -E "$PAT" | grep -F -- "$KEY" | awk '{print $1}'); do
    kill "$pid" 2>/dev/null && echo "已停 $pid"
  done
  sleep 1
fi
ps -eo pid,etimes,rss,args | grep -E "$PAT" | awk '{printf "%s %ss %dMB ", $1, $2, $3/1024; for (i=4;i<=NF;i++) printf "%s ", $i; print ""}' | cut -c1-220
echo "--- 共 $(ps -eo args | grep -cE "$PAT") 个"
