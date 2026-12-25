#!/usr/bin/env python3
"""列出语料里多 proc 的配对（top 声明了通道或者实例化了别的 proc），逗号分隔，直接给 viaproc hunt 的 --only 用。

  python scripts/net_tags.py <语料目录>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from viaproc import net  # noqa: E402

tags = [d.name for d in sorted(Path(sys.argv[1]).iterdir())
        if (d / "raw.ir").exists() and (d / "opt.ir").exists()
        and any(net.is_network((d / f).read_text()) for f in ("raw.ir", "opt.ir"))]
if not tags:
    sys.exit("一个多 proc 的配对都没找到：语料目录不对？")
print(",".join(tags))
