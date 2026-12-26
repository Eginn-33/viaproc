# ViaProc

*Xiaofeng Chen ([ORCID 0009-0005-5442-505X](https://orcid.org/0009-0005-5442-505X)) · VIATREE Research, VIATREE LLC*

Repository: <https://github.com/Eginn-33/viaproc> · Archived at Zenodo: version 2.0.0, DOI
[10.5281/zenodo.25661986](https://doi.org/10.5281/zenodo.25661986); version 1.0.0, DOI
[10.5281/zenodo.25241598](https://doi.org/10.5281/zenodo.25241598)

Unbounded, certificate-producing equivalence checking for [Google XLS](https://github.com/google/xls) procs
before and after optimization.

XLS's own `check_ir_equivalence_main` compares the first *N* activations of two procs
(`--activation_count` is mandatory). When ViaProc proves two procs equivalent, the result holds for **any
number of activations** under the model described in [What "equivalent" means](#what-equivalent-means)
(blocking receives always get data; assertions ignored by default); otherwise it reports a concrete difference
or `UNKNOWN`. It does not ask you to trust it:

| verdict | what you get | who confirms it |
|---|---|---|
| `EQUIVALENT` | `cert.json`: a bit-level relation between the two state spaces + range constraints + linear arithmetic relations between state elements + ordered internal correspondence points; for a multi-proc package additionally `net.json`, which ties one such certificate per proc pair to the proc network | an independent checker (`viaproc check`, `viaproc check-net`) re-proves every obligation with **Z3 and Bitwuzla** |
| `DIFFERENT` | `cex.json`: concrete input queues for every channel | replayed on XLS's own interpreter `eval_proc_main` (`confirmed_official: true`); when the interpreter cannot confirm it, the verdict rests on this tool's own simulation and is reported as such |
| `UNKNOWN` | the reason | — (it is reported as unknown, never rounded up) |

The search that finds certificates is untrusted; a bug there can only produce `UNKNOWN`, a certificate that
the checker rejects, or a `DIFFERENT` that `eval_proc_main` does not confirm (reported as unconfirmed). The
trusted base of `EQUIVALENT` is `viaproc/check.py`, `viaproc/ir.py`, `viaproc/sem.py`, for multi-proc packages
`viaproc/net.py`, and the two solvers; an unconfirmed `DIFFERENT` additionally rests on `viaproc/sim.py`.
`sem.py` is differentially tested against `eval_proc_main` (concrete back end; see the paper, Section 7.2, for
what that test does and does not cover).

`viaproc check` and `viaproc check-net` end with one line that says what was certified, e.g.
`CERTIFIED  mode=ignore obs_recv=true solvers=z3,bitwuzla conflict_free=true`. Exit code 0 only for that full
case; 2 if only one solver confirmed (or only one was asked); 3 if the single-send/receive assumption was not
proved; 1 if rejected. `--expect-mode` and `--require-recv` reject a certificate that proves a weaker notion
than the one you need.

## Status

**Version 2 (December 2026)** addresses, in part, two of the limitations of version 1. The numbers of
version 1 below were not re-run. The new steps are reached only where version 1 stopped (an `UNKNOWN` verdict,
or a package that was out of scope), so by construction no earlier verdict changes; as a check, 100 quickly
proved pairs were proved again with the version-2 code and give certificates identical to the archived ones.
All 1758 archived version-1 certificates were also validated again with the version-2 checker: every one is
accepted by both solvers.

- **Arithmetic relations between state elements.** A third proof round guesses linear equalities
  (`x - y = c`, `x + y = c`, `x + y - z = c`, `x - y - z = c`, modulo 2^W), orderings `x ≥ y` and difference
  bounds `lo ≤ x - y ≤ hi` from simulation and refines them with solver counterexamples like every other
  candidate. They appear in the certificate as `lin` constraints (format `viaproc-cert/2`) and are re-proved
  by the independent checker. On six small
  state re-encodings written for this feature (`bench/arith/`), version 1 answers `UNKNOWN` on all six and
  version 2 proves all six, each certificate accepted by both solvers. On the 174 records that
  version 1 left `UNKNOWN` (86 optimizer-pair records in the two assertion modes, 88 mutants) the third round, with a fresh 300 s each, decides
  none: the 86 pair records and 4 mutants run out of time again, before the new relations come into play.
- **Multi-proc packages.** A package whose top proc declares channels or instantiates other procs is
  elaborated into its proc network; the tool checks that both sides have the same network (instances,
  channel wiring, channel declarations), splits it into one package per proc, and proves the proc pairs with
  the single-proc method. A network certificate (`net.json`) lists the per-proc certificates; `viaproc check-net`
  re-elaborates, re-splits and re-checks all of them. Of the 79 pairs that
  version 1 left out of scope, 25 are proved (94 proc instances, all 25 network certificates accepted by
  `check-net`) and 54 are `UNKNOWN`: in 51 some proc leaves the order of two channel operations open, in 3 a
  proc has several operations on one channel that are not all ordered alike.
  On all 25, `eval_proc_main` prints the same outputs for both networks (20 random input sets of up to 64
  activations each: 495 of the 500 sets compared, 41754 output values; 3 of the 25 send nothing to compare). Of 88 valid mutants of these networks (from 23 of the 25 packages; the other two offer no place to
  change), 80 are `UNKNOWN` and 8 are proved `EQUIVALENT`. In those 8 the changed value reaches only an
  `assert` (7) or a `trace` (1), never a `send` or `receive` (by a textual data-dependence analysis in `scripts/net_mutants.py`), so equal outputs
  in the default mode are expected and the interpreter runs are not independent
  evidence. `eval_proc_main` shows a difference for 63 of the 80 and for none of the 8. The mutants change a node or an
  initial value inside a proc, so they test the per-proc proofs again, not the network-level checks. The network path never answers `DIFFERENT`.

The full evaluation has been run (2026-12-14; the differential test of the semantics was repeated on
2026-12-15 with a stricter comparison). Most of the numbers below are taken from the tables that
`scripts/paper_tables.py` generates from the raw run records; the rest were counted from the same records and
logs. The complete tables are in [paper/eval-tables.md](paper/eval-tables.md) and are
discussed in Section 7 of [the paper](paper/viaproc-paper.md).

- **Semantics.** 3246 IR files were run against `eval_proc_main` on random inputs (9824 input sets, ten
  activations each). For 3195 files outputs were compared and agree. For 43 files every input set fails an
  assertion in the first activation, so there is no output to compare. 8 files are outside the supported
  subset. None disagrees. When both sides stop at a failing assertion after the first activation (179 input
  sets), they must stop in the same activation and the outputs before it are compared.
- **Optimizer input/output pairs.** Of 1698 pairs (131 XLS example and module procs, 406 extracted leaf procs,
  1161 flag variants), 1619 are in scope. 1544 are proved `EQUIVALENT` for an unbounded number of activations,
  each with a certificate accepted by both solvers. 75 are `UNKNOWN`; all of them are instances of four designs
  (`aes_ctr`, `ghash`, and the zstd `HuffmanDecoder` and `HuffmanRawWeightsDecoder`). None is `DIFFERENT` under the
  `ignore` notion (with assertions compared, 214 of the 225 in-scope pairs are `EQUIVALENT` and 11 `UNKNOWN`):
  the evaluation found no optimizer bug, but it does not rule one out in the 75 undecided pairs.
- **Official bounded check on the same pairs.** `check_ir_equivalence_main` (Z3 backend) with 1 to 64
  activations and 60 s per call completes on 164 of the 1619. On 568 it stops because it cannot translate `trace`
  nodes, on 9 at an internal check, on the other 878 at a timeout. Only its Z3 backend was used (its Bitwuzla
  backend was not tried). The budgets are not equal: over the 1619 pairs the official check used 68335 s in total
  (at most 7 × 60 s per pair, stopping at the first timeout), ViaProc 76860 s (300 s per proof round; the
  undecided pairs took 728–923 s each).
- **Machine-generated broken variants.** Of 1014 valid mutants, 882 are reported `DIFFERENT` under the `ignore`
  notion; for 874 the counterexample makes `eval_proc_main` produce different outputs. For the other 8 the
  counterexample violates an assertion of the *original* design in the same or an earlier activation than the
  difference, so the interpreter aborts on both files; they are not counted as confirmed. Re-run in `assume`
  mode (assertion-respecting inputs only), 4 of the 8 are `DIFFERENT` with an interpreter-confirmed
  counterexample, 3 are `EQUIVALENT` and 1 is `UNKNOWN`. Of the remaining valid mutants, 44 are proved `EQUIVALENT`, 88 are `UNKNOWN`. Three mutants differ
  only after more than 2000 activations. The official bounded check reports a difference for none of the 44 mutants
  that ViaProc calls equivalent; it completes on 15 of them and times out on the other 29.
- **Pass-by-pass validation.** `viaproc steps` on all 461 in-scope designs of the first two corpora: 36096
  optimizer steps tried, 36028 proved, 68 undecided, none different. 400 designs get a complete chain of
  per-pass certificates, each accepted by `check-steps` with both solvers; the other 61 run out of the 1500 s
  budget or contain an undecided step. No design that the direct proof leaves `UNKNOWN` gets a complete chain.
  The chains themselves are not archived; their run summaries (`steps*.jsonl`) are, and
  `scripts/rebuild_chains.py` regenerates and re-checks any of them.

All times in the tables are wall-clock times measured while several runs shared the machine. The version-1
runs were made on one laptop. Of the version-2 runs, part was made on that laptop and part on a server (a
22-core virtual machine); Section 7.7 of the paper lists which, and a verdict that depends on a time limit
need not be the same on both.

## Quick start

```bash
pip install z3-solver bitwuzla
export XLS_DIR=/path/to/xls-release        # needs opt_main, check_ir_equivalence_main and eval_proc_main
                                           # (eval_proc_main is not in the XLS release archive; see "Tool versions
                                           # used so far" at the end of "Corpora and regression")
export PYTHONPATH=/path/to/this/repo

python -m viaproc prove  raw.ir opt.ir -o out/      # EQUIVALENT / DIFFERENT / UNKNOWN
python -m viaproc check  raw.ir opt.ir out/cert.json
python -m viaproc replay raw.ir opt.ir out/cex.json

python -m viaproc steps raw.ir -o chain/ --expect opt.ir         # one certificate per optimizer pass
python -m viaproc check-steps chain/ --raw raw.ir --opt opt.ir   # re-check the whole chain independently

python -m viaproc prove     net_raw.ir net_opt.ir -o out/        # multi-proc package: writes out/net.json + out/certs/
python -m viaproc check-net net_raw.ir net_opt.ir out/           # re-check the network certificate independently
```

`prove` exits 0 / 1 / 2 for equivalent / different / unknown. `check --dump-smt dir/` writes every proof
obligation as a standalone SMT-LIB file (`QF_BV`, or `QF_AUFBV` when whole arrays or uninterpreted
multiplication are in use), so any third solver can re-check it.

## What "equivalent" means

- Every activation, each input channel offers an arbitrary value (and an arbitrary *valid* bit if the channel
  has a non-blocking receive); blocking receives always succeed — stalls are not modeled.
- Compared per activation: for each output channel, whether a send fired and its data; for each input channel,
  whether the value was consumed (`--no-recv` drops the second part). The relative order of the channel
  operations within one activation is not compared for a single proc (for proc networks it is required to be
  the same on both sides, see below). In `assume` and `strict` mode, sends made in an activation before an
  assertion fails in it are not compared.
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
8. **Third round** — only if the second round fails as well: the second-round settings plus arithmetic
   relations between state elements (linear equalities, orderings, difference bounds; certificate format
   `viaproc-cert/2`). Pairs proved in the first two rounds are unaffected.
9. **Multi-proc packages** — elaborate the proc network from the top proc, require the same network on both
   sides, prove each proc pair with steps 1–8, and accept the package only if every pair is `EQUIVALENT` with a
   certificate confirmed by both solvers and the single-send/receive assumption proved, **and** the channel
   operations of every proc are totally ordered by token and data dependence, in the same order on both
   sides. The last condition matters because an XLS activation can stop at a blocking receive after its
   earlier sends took effect, and because the interpreter orders operations that dependences leave unordered
   by the shape of the whole node graph: two procs that agree on every activation can make one network
   deadlock and not the other (`bench/net/order_swap/`, `bench/net/unordered/`, both rejected). The instances must
   also be instantiated in the same order, since the interpreter runs them in that order and a non-blocking
   receive can see the difference (`bench/net/inst_order/`, rejected). The argument is in
   [docs/证书格式.md](docs/证书格式.md), Section 6, and Section 4 of the paper.

**Pass-by-pass validation** (`viaproc steps`) re-runs `opt_main` with an IR dump after every pass, proves each
change separately and writes a chain of ordinary certificates; `check-steps` validates the chain with the
certificate checker alone. A failing step names the pass that broke the design.

## Corpora and regression

All commands run from a working directory that contains `xls/` (an official XLS release) and `src/`
(the XLS source tree of the same version), or with `XLS_DIR` / `XLS_SRC` pointing at them.

```bash
bash scripts/build_all.sh      # corpus/ (XLS examples and modules), corpus_split/ (one leaf proc per package),
                               # corpus_var/ (opt_main flag variants); every pair is a real opt_main input/output
bash scripts/regress.sh        # smoke test, differential test vs. eval_proc_main, regression proofs, deep-bug demo,
                               # and the version-2 items; one named PASS/FAIL line per item, exit 0 iff none fails
                               # (ws_pe_fwd is printed as KNOWN, not PASS, when Z3 misses the 120 s limit of the
                               # development script on one obligation and only Bitwuzla confirms it)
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
# version 2
bash scripts/build_arith.sh corpus_arith                               # state re-encoding benchmark (bench/arith)
python -m viaproc hunt corpus_arith -o results_arith_v1 --no-third-round   # Table 11: without the third round
python -m viaproc hunt corpus_arith -o results_arith                       # Table 11: version 2
python -m viaproc mutants corpus_arith -o results_arith --per-pair 5       # mutants of the benchmark
python scripts/third_round.py results/corpus third/third.corpus.jsonl  # third round on every earlier UNKNOWN record
                               # (the same for corpus_split and corpus_var)
for c in corpus corpus_var; do         # the multi-proc packages of both corpora; writes the network certificates
  tags=$(python scripts/net_tags.py $c) || break
  python -m viaproc hunt $c -o results_net/$c --only "$tags" --official-depths "" --budget 300
done
python scripts/net_mutants.py corpus results_net/corpus third/net_mutants2.jsonl --strict-eq
                               # broken networks: ViaProc's verdict, and both complete networks on eval_proc_main
                               # (--recheck <old.jsonl> keeps the verdicts of an earlier run and repeats only the
                               # interpreter runs. This is how third/net_mutants2.jsonl was made: the first run is kept
                               # only as the source of the verdicts, its interpreter results are superseded)
python scripts/net_mutants.py corpus results_net/corpus third/net_originals.jsonl --originals
                               # the packages proved equivalent themselves, raw.ir against opt.ir on eval_proc_main
python scripts/net_flat_check.py corpus results_net/corpus third/net_flat_check.json
                               # the rewriting used for the two runs above: renaming procs does not change outputs
python scripts/net_extract_check.py --summary third/extract_check.json corpus corpus_var
                               # every split-out proc accepted by opt_main and by our parser
python scripts/tamper_v2.py lin|net|order <A.ir> <B.ir> tmp_t
                               # tampering tests: lin certificates, network certificates, the pairs in bench/net
python scripts/v2_tables.py paper/v2-tables.md third=... arith_v1=... arith=... arith_mut=... net=... \
    net_mut=third/net_mutants2.jsonl net_orig=third/net_originals.jsonl     # Tables 10-12 and the counts of 7.7
```

**Reproducing from the artifact bundle.** The bundle written by `scripts/pack.py` contains this repository,
the three corpora, the raw run records, and the certificates and counterexamples of all version-1 pair and mutant
verdicts. The per-pass chains are archived as run summaries (`steps*.jsonl`); they can be regenerated with
`viaproc steps` and re-checked with `viaproc check-steps`. One script checks the bundle without repeating the
runs. The script re-checks the version-1 results only. The bundle of version 2.0.0 also holds run records behind
Section 7.7 of the paper: `evidence/results_arith_v1/` and `evidence/results_arith/` (the re-encoding
benchmark, with the six `lin` certificates and the records of its mutants), `evidence/results_net/` (the
network runs, with the 25 network certificates) and `evidence/results_v2/` (`third/`: ten files — third-round records, interpreter runs on networks, renaming check,
`opt_main` test and differential test of the split-out procs, output of the final regression run and reprove
sample; `recheck_v2/`: re-validation of the 1758 version-1 certificates). `scripts/v2_tables.py` regenerates
`paper/v2-tables.md` from them without reading an IR file (the command is in
[docs/使用说明.md](docs/使用说明.md), Section 6). Not bundled: the split-out proc files, the mutated network
files, the network certificates of the eight network mutants proved equivalent, the output of the first run of the
network mutants (its verdicts are carried over into `net_mutants2.jsonl`), and the per-item logs of the
regression run. The IR files of the re-encoding benchmark and of its mutants are not bundled either, because
each records the absolute path that its DSLX source had on the machine where the benchmark was built.
`scripts/build_arith.sh` builds the benchmark again (the mutants are then made by `viaproc mutants`); the
rebuilt files record another path and so, in general, have digests different from those recorded in the
bundle. The six certificates are therefore re-established by proving and checking again (`scripts/regress.sh`
does this for the six pairs). The 21 counterexamples and the one certificate of the benchmark's mutants cannot
be replayed or checked from the bundle either; re-run
`python -m viaproc mutants corpus_arith -o results_arith --per-pair 5` on the rebuilt benchmark (`regress.sh`
does not do this).

```bash
export XLS_DIR=/path/to/xls-release PY=/path/to/python-with-z3-and-bitwuzla
# XLS_DIR must also contain eval_proc_main (from xlsynth v0.65.2)
bash <bundle>/repo/scripts/repro_bundle.sh <bundle>
```

It verifies every file against `MANIFEST.tsv`, runs the smoke test and the deep-bug demo, regenerates the
tables from the raw records and compares them byte for byte with `paper/eval-tables.md`, re-validates every
version-1 pair certificate with the independent checker, replays every version-1 mutant counterexample on `eval_proc_main`,
re-proves a sample of pairs from scratch, comparing the certificates, and regenerates three chains with
`viaproc steps`, re-checks them with `viaproc check-steps` and compares them with their run summaries. The extra stage `rebuild` (requested by passing
`rebuild` as a second argument, with `XLS_SRC` pointing at the XLS source tree of the same version)
regenerates the three corpora from the sources and compares them with the bundled ones. Details:
[docs/使用说明.md](docs/使用说明.md), Section 6.

Benchmarks are named `<upstream path>--<proc name>`, e.g. `modules.zstd.ram_demux--RamDemux` for the proc
`RamDemux` in `xls/modules/zstd/ram_demux.x`; variants add `@<flag set>`.

Tool versions used so far: XLS release `v0.0.0-11443-g938f98bd2` (source commit `938f98b`), `eval_proc_main`
from xlsynth v0.65.2 (the XLS release archive does not ship it; it was put into the same directory),
z3-solver 5.5.0, bitwuzla 0.11.1, Python 3.12, Ubuntu 24.04.

## Limitations

- No stall semantics for a single proc (blocking receives always succeed). For proc networks, stalls and
  partial activations are covered by requiring every proc's channel operations to be totally ordered, in the
  same order on both sides. A network with a proc whose channel operations are independent of each other
  within an activation, or in which the optimizer changed the order (for example removed a token dependency),
  ends as `UNKNOWN`; this rules out 54 of the 79 networks of the corpora.
- Multi-proc packages are proved instance by instance and only when the optimizer kept the proc network
  (same instances, same channel wiring and declarations). The verdict on a network is `EQUIVALENT` or
  `UNKNOWN`, never `DIFFERENT`: a proc pair that differs in isolation may still be equivalent in its context,
  and context-dependent equivalence (a proc that is only correct for the inputs its neighbour actually sends)
  is not proved. Old-style packages with global channels are out of scope.
- Arithmetic relations are linear with coefficients ±1 over at most three state elements, plus orderings and
  difference bounds between two; products, residues modulo a non-power of two, relations that hold only in
  some phases and relations involving elements of arrays kept whole are not expressible and end as `UNKNOWN`.

## How to cite

Xiaofeng Chen. *ViaProc: Certificate-Producing Unbounded Equivalence Checking for XLS Procs.* VIATREE Research,
VIATREE LLC, 2026. Version 2.0.0: DOI [10.5281/zenodo.25661986](https://doi.org/10.5281/zenodo.25661986)
(version 1.0.0: DOI [10.5281/zenodo.25241598](https://doi.org/10.5281/zenodo.25241598)).

```bibtex
@misc{chen2026viaproc,
  author    = {Chen, Xiaofeng},
  title     = {{ViaProc}: Certificate-Producing Unbounded Equivalence Checking for {XLS} Procs},
  year      = {2026},
  publisher = {Zenodo},
  version   = {2.0.0},
  doi       = {10.5281/zenodo.25661986},
  url       = {https://doi.org/10.5281/zenodo.25661986}
}
```

## License

Apache-2.0, Copyright 2026 VIATREE LLC. The corpus IR files are derived from XLS (Apache-2.0). The paper
(`paper/viaproc-paper.*`) is licensed under CC BY 4.0.
