#!/usr/bin/env python3
"""开发用：看变体语料里 opt_main 失败的原因分布。"""
import json
import sys
from collections import Counter

idx = json.load(open(sys.argv[1] if len(sys.argv) > 1 else "corpus_var/index.json"))
c = Counter((m["variant"], m.get("err", "")[:150]) for m in idx if m.get("opt_rc") != 0)
for k, v in c.most_common(10):
    print(v, k)
