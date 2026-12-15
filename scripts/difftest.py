#!/usr/bin/env python3
"""对拍：本工具的语义 vs XLS 官方 IR 解释器。在工作目录里跑，结果写到当前目录的 difftest_<语料目录名>.json。

对语料里每个单 proc 的 raw.ir 和 opt.ir，各取若干组随机输入队列，
比较两边每个发送通道的输出序列是否完全一致。

一组输入让两边中途停下（断言失败，或阻塞接收没数据）时：两边必须停在同一次激活，
并且停下之前那几次激活的输出也要一致（官方解释器按停下之前的激活次数重跑一遍来取）。
第一次激活就停的那一组没有输出可比，记作"未比较"（skipped）；一份文件每一组都这样，
它的结论就是 not_compared，不算 match。

每份文件记录：compared 比过输出的组数（其中 prefix 组是中途停下、只比了停下之前的部分），
skipped 未比较的组数，stops 中途停下的各组按原因分的个数（assert 断言失败 / stall 阻塞接收没数据），
values 比过的输出值个数（0 表示比的是空序列），sha256 这份 IR 文件的指纹
（三份语料里有内容完全相同的文件，出表时按指纹数不同的文件有多少份）。
"""
import hashlib
import json
import os
import random
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.setrecursionlimit(100000)

from viaproc import ir, sim, xls  # noqa: E402

CORPUS = Path(os.environ.get("CORPUS", "corpus"))   # 换语料目录：CORPUS=corpus_split
RUNS = int(sys.argv[1]) if len(sys.argv) > 1 else 6
TICKS = int(sys.argv[2]) if len(sys.argv) > 2 else 12
ONLY = sys.argv[3] if len(sys.argv) > 3 else None
STOP_WORD = {"stall": "deadlock", "assert": "assert"}   # 我这边的停下原因 -> 官方报错里对应的词


class _CountingSim(sim.Sim):
    """数 step 被调了几次，由此知道停下之前完整跑完了几次激活。"""
    steps = 0

    def step(self, *a, **k):
        _CountingSim.steps += 1
        return super().step(*a, **k)


sim.Sim = _CountingSim   # run_fifo 按名字取 Sim


def same_outputs(mine, theirs):
    """两边每个发送通道的输出序列是否一致。返回 (一致?, 不一致的说明, 比过的输出值个数)。"""
    n = 0
    for ch, vals in mine.items():
        if theirs.get(ch, []) != vals:
            return False, f"通道 {ch}: 我 {str(vals)[:120]} 官方 {str(theirs.get(ch))[:120]}", n
        n += len(vals)
    return True, "", n


def main():
    index = json.loads((CORPUS / "index.json").read_text())
    rng = random.Random(20261213)
    results = []
    for m in index:
        if m.get("opt_rc") != 0 or m.get("raw", {}).get("procs", 1) != 1:
            continue
        if ONLY and ONLY not in m["tag"]:
            continue
        for which in ("raw", "opt"):
            path = CORPUS / m["tag"] / f"{which}.ir"
            rec = {"tag": m["tag"], "which": which, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            t0 = time.time()
            try:
                pkg = ir.parse_package(path.read_text())
            except ir.Unsupported as e:
                rec.update(status="unsupported", detail=str(e))
                results.append(rec)
                print(f"unsupported    {m['tag'][:52]:52s} {which} {e}", flush=True)
                continue
            except Exception as e:  # noqa
                rec.update(status="parse_error", detail=f"{type(e).__name__}: {e}"[:200])
                results.append(rec)
                print(f"parse_error    {m['tag'][:52]:52s} {which} {type(e).__name__}: {str(e)[:150]}", flush=True)
                continue
            status, detail = "match", ""
            compared = prefix = skipped = values = 0
            stops = {}
            try:
                for r in range(RUNS):
                    queues = sim.random_queues(pkg, TICKS, rng)
                    _CountingSim.steps = 0
                    mine, stalled = sim.run_fifo(pkg, queues, TICKS)
                    theirs, err = xls.eval_proc(str(path), pkg, queues, TICKS)
                    if theirs is None:
                        word = STOP_WORD.get(stalled)
                        if word is None or word not in err.lower():
                            status, detail = "official_error", err
                            break
                        done = _CountingSim.steps - 1   # 停下之前完整跑完的激活次数
                        # 两边要停在同一次激活：官方只跑 done+1 次也必须报同样的错，只跑 done 次必须不报错
                        more, err_more = xls.eval_proc(str(path), pkg, queues, done + 1)
                        if more is not None or word not in err_more.lower():
                            status = "mismatch"
                            detail = f"run {r} 我在第 {done} 次激活（从 0 数）停下（{stalled}），官方跑 {done + 1} 次: {err_more or '没停'}"[:300]
                            break
                        stops[stalled] = stops.get(stalled, 0) + 1
                        if done == 0:
                            skipped += 1                # 第一次激活就停，没有输出可比
                            continue
                        before, err_before = xls.eval_proc(str(path), pkg, queues, done)
                        if before is None:
                            status = "mismatch"
                            detail = f"run {r} 我在第 {done} 次激活（从 0 数）停下（{stalled}），官方跑 {done} 次就报错: {err_before}"[:300]
                            break
                        ok, why, n = same_outputs(mine, before)
                        if not ok:
                            status, detail = "mismatch", f"run {r} 停下之前的 {done} 次激活，{why}"
                            break
                        compared += 1
                        prefix += 1
                        values += n
                        continue
                    if stalled:
                        status, detail = "mismatch", "我这边停了，官方没停"
                        break
                    ok, why, n = same_outputs(mine, theirs)
                    if not ok:
                        status, detail = "mismatch", f"run {r} {why}"
                        break
                    compared += 1
                    values += n
                if status == "match" and compared == 0:
                    status = "not_compared"             # 每一组都在第一次激活停下
            except ir.Unsupported as e:
                status, detail = "unsupported", str(e)
            except Exception as e:  # noqa
                status, detail = "my_error", f"{type(e).__name__}: {e} | " + traceback.format_exc().strip().splitlines()[-3][:160]
            rec.update(status=status, detail=detail, compared=compared, prefix=prefix, skipped=skipped,
                       stops=stops, values=values, secs=round(time.time() - t0, 2))
            results.append(rec)
            print(f"{status:14s} {m['tag'][:52]:52s} {which} {compared}/{RUNS} 只比到停下之前 {prefix} 未比较 {skipped} "
                  f"输出值 {values} {detail[:150]}", flush=True)
    from collections import Counter
    c = Counter(r["status"] for r in results)
    print("\n汇总:", dict(c))
    print("组数: 比过输出", sum(r.get("compared", 0) for r in results),
          "其中只比到停下之前", sum(r.get("prefix", 0) for r in results),
          "未比较", sum(r.get("skipped", 0) for r in results))
    Path(f"difftest_{CORPUS.name}.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
