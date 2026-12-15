# ViaProc

*VIATREE Research / VIATREE LLC*

Repository: <https://github.com/Eginn-33/viaproc> · Archived at Zenodo: DOI
[10.5281/zenodo.25241598](https://doi.org/10.5281/zenodo.25241598)

Unbounded, certificate-producing equivalence checking for [Google XLS](https://github.com/google/xls) procs
before and after optimization.

XLS's own `check_ir_equivalence_main` compares the first *N* activations of two procs
(`--activation_count` is mandatory). ViaProc answers for **any number of activations**, and it does not ask
you to trust it:

| verdict | what you get | who confirms it |
|---|---|---|
| `EQUIVALENT` | `cert.json`: a bit-level relation between the two state spaces + range constraints + ordered internal correspondence points | an independent checker (`viaproc check`) re-proves every obligation with **Z3 and Bitwuzla** |
| `DIFFERENT` | `cex.json`: concrete input queues for every channel | replayed on XLS's own interpreter `eval_proc_main` |
| `UNKNOWN` | the reason | — (it is reported as unknown, never rounded up) |

The search that finds certificates is untrusted; a bug there can only produce `UNKNOWN` or a certificate that
the checker rejects. The trusted base is `viaproc/check.py`, `viaproc/ir.py`, `viaproc/sem.py` and the two
solvers. `sem.py` is differentially tested against `eval_proc_main`.

## Status

The full evaluation has been run (2026-12-14). Every number below is generated from the raw run records by
`scripts/paper_tables.py`; the complete tables are in [paper/eval-tables.md](paper/eval-tables.md) and are
discussed in Section 7 of [the paper](paper/viaproc-paper.md).

- **Semantics.** 3246 IR files were run against `eval_proc_main` on random inputs: 3238 agree on every
  activation, 8 contain an operation outside the supported subset, none disagrees.
- **Optimizer input/output pairs.** Of 1698 pairs (131 XLS example and module procs, 406 extracted leaf procs,
  1161 flag variants), 1619 are in scope. 1544 are proved `EQUIVALENT` for an unbounded number of activations,
  each with a certificate accepted by both solvers. 75 are `UNKNOWN`; all of them are instances of four designs
  (`aes_ctr`, `ghash`, and the zstd `HuffmanDecoder` and `HuffmanRawWeightsDecoder`). None is `DIFFERENT`: no
  optimizer bug was found.
- **Official bounded check on the same pairs.** `check_ir_equivalence_main` with 1 to 64 activations and 60 s
  per call completes on 164 of the 1619; on the others it times out or cannot translate the proc.
- **Machine-generated broken variants.** Of 1014 valid mutants, 882 are reported `DIFFERENT` (874 confirmed by
  replay on `eval_proc_main`; in the other 8 the interpreter stops at a failing assertion before the difference
  and they are not counted as confirmed), 44 are proved `EQUIVALENT`, 88 are `UNKNOWN`. Three mutants differ
  only after more than 2000 activations. The official tools refute no mutant that ViaProc calls equivalent.
- **Pass-by-pass validation.** `viaproc steps` on all 461 in-scope designs of the first two corpora: 36096
  optimizer steps tried, 36028 proved, 68 undecided, none different. 400 designs get a complete chain of
  per-pass certificates, each accepted by `check-steps` with both solvers; the other 61 run out of the 1500 s
  budget or contain an undecided step. No design that the direct proof leaves `UNKNOWN` gets a complete chain.

All times in the tables are wall-clock times measured while several runs shared the machine.

## Quick start

```bash
pip install z3-solver bitwuzla
export XLS_DIR=/path/to/xls-release        # needs opt_main, eval_proc_main, check_ir_equivalence_main
export PYTHONPATH=/path/to/this/repo

python -m viaproc prove  raw.ir opt.ir -o out/      # EQUIVALENT / DIFFERENT / UNKNOWN
python -m viaproc check  raw.ir opt.ir out/cert.json
python -m viaproc replay raw.ir opt.ir out/cex.json

python -m viaproc steps raw.ir -o chain/ --expect opt.ir         # one certificate per optimizer pass
python -m viaproc check-steps chain/ --raw raw.ir --opt opt.ir   # re-check the whole chain independently
```

`prove` exits 0 / 1 / 2 for equivalent / different / unknown. `check --dump-smt dir/` writes every proof
obligation as a standalone SMT-LIB file (`QF_BV`, or `QF_AUFBV` when whole arrays or uninterpreted
multiplication are in use), so any third solver can re-check it.

## What "equivalent" means

- Every activation, each input channel offers an arbitrary value (and an arbitrary *valid* bit if the channel
  has a non-blocking receive); blocking receives always succeed — stalls are not modelled.
- Compared per activation: for each output channel, whether a send fired and its data; for each input channel,
  whether the value was consumed (`--no-recv` drops the second part).
- Assertions: `--mode ignore` (default), `assume`, or `strict`.
- No bound on the number of activations.

Details, the certificate format and the soundness argument: [docs/证书格式.md](docs/证书格式.md) (Chinese) and
Section 4 of [the paper](paper/viaproc-paper.md) (English).

## How it works

1. **Cheap difference search** — random pre-loaded input queues on both procs, then long random runs.
2. **Guess** — joint random simulation; state bits with identical (or complementary, or constant) value
   sequences form candidate classes. Arrays are generalized element-wise; memories of 64 or more elements are
   kept as one solver array instead of being expanded.
3. **Refine** — ask the solver for a state satisfying the candidate whose successor violates it; recompute the
   successor concretely, add it as a sample, re-derive. Repeat until inductive.
4. **Internal correspondence points** — pair internal nodes of the two procs that agree on all samples, prove
   each pair equal with *both* solvers, and substitute.
5. **Certificate + independent check** — `init`, every lemma, `step`, `prop` must be `unsat` in Z3 and Bitwuzla.
6. **If no certificate** — BMC from the initial state; any difference is replayed on `eval_proc_main`.
7. **Second round** — only if there is still neither a certificate nor a difference: prove again with
   commutative operands in a fixed order, equalities that hold only in some phases of a state machine,
   counterexample-driven pruning of correspondence candidates, and wide multiplication/division first treated
   as uninterpreted functions. Pairs proved in the first round are unaffected.

**Pass-by-pass validation** (`viaproc steps`) re-runs `opt_main` with an IR dump after every pass, proves each
change separately and writes a chain of ordinary certificates; `check-steps` validates the chain with the
certificate checker alone. A failing step names the pass that broke the design.

## Corpora and regression

All commands run from a working directory that contains `xls/` (an official XLS release) and `src/`
(the XLS source tree of the same version), or with `XLS_DIR` / `XLS_SRC` pointing at them.

```bash
bash scripts/build_all.sh      # corpus/ (XLS examples and modules), corpus_split/ (one leaf proc per package),
                               # corpus_var/ (opt_main flag variants); every pair is a real opt_main input/output
bash scripts/regress.sh        # smoke test, differential test vs. eval_proc_main, regression proofs, deep-bug demo
python scripts/tamper_chain.py corpus/examples.memory_proc--Memory tmp_tamper
                               # tampering test of Section 7.6 of the paper: builds a per-pass chain, damages a copy
                               # of it in five ways and runs check-steps on each; exit 0 iff the intact chain is
                               # accepted and every damaged one is rejected (tmp_tamper is a scratch directory
                               # that the script creates and deletes)
bash scripts/hunt_par.sh hunt    corpus_split results_split 4 --modes ignore --budget 300
bash scripts/hunt_par.sh mutants corpus       results       4 --per-pair 5
bash scripts/full_run.sh 5     # everything above over all three corpora, resumable (see docs/使用说明.md)
python scripts/steps_batch.py corpus results/corpus              # pass-by-pass validation of every pair
python scripts/paper_tables.py tables/eval-tables.md package=results/corpus proc=results/corpus_split variant=results/corpus_var
python scripts/paper_splice.py tables/eval-tables.md paper/viaproc-paper.md   # copy the tables into Section 7
python scripts/make_tables.py data/ examples=results split=results_split   # the same counts as a Chinese summary
```

**Reproducing from the artifact bundle.** The bundle written by `scripts/pack.py` contains this repository,
the three corpora and every raw record, certificate and counterexample of the evaluation. One script checks it
without repeating the runs:

```bash
export XLS_DIR=/path/to/xls-release PY=/path/to/python-with-z3-and-bitwuzla
bash <bundle>/repo/scripts/repro_bundle.sh <bundle>
```

It verifies every file against `MANIFEST.tsv`, runs the smoke test and the deep-bug demo, regenerates the
tables from the raw records and compares them byte for byte with `paper/eval-tables.md`, re-validates every
certificate with the independent checker, replays every counterexample on `eval_proc_main`, and re-proves a
sample of pairs from scratch, comparing the certificates. The extra stage `rebuild` (requested by passing
`rebuild` as a second argument, with `XLS_SRC` pointing at the XLS source tree of the same version)
regenerates the three corpora from the sources and compares them with the bundled ones. Details:
[docs/使用说明.md](docs/使用说明.md), Section 6.

Benchmarks are named `<upstream path>--<proc name>`, e.g. `modules.zstd.ram_demux--RamDemux` for the proc
`RamDemux` in `xls/modules/zstd/ram_demux.x`; variants add `@<flag set>`.

Tool versions used so far: XLS release `v0.0.0-11443-g938f98bd2` (source commit `938f98b`), `eval_proc_main`
from xlsynth v0.65.2, z3-solver 5.5.0, bitwuzla 0.11.1, Python 3.12, Ubuntu 24.04.

## Limitations

- No stall semantics (blocking receives always succeed).
- One proc per IR file; procs that declare channels or instantiate other procs are out of scope (multi-proc
  packages are handled by extracting each leaf proc).
- The relation language is bit equalities / complements / constants / per-leaf ranges / equalities conditional
  on one state element. Invariants needing arithmetic between state elements end as `UNKNOWN`.

## License

Apache-2.0, Copyright 2026 VIATREE LLC. The corpus IR files are derived from XLS (Apache-2.0).
