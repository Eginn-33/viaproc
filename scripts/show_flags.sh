#!/usr/bin/env bash
# 打印 XLS 官方工具的主要参数（只读）
cd "${XLS_DIR:-xls}" || exit 1
for t in "$@"; do
  echo "=================== $t"
  ./"$t" --helpfull 2>&1 | awk '
    /^  Flags from / { keep = ($0 ~ /xls\//) ; if (keep) print; next }
    keep { print }
  ' | cut -c1-260
done
