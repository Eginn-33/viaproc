# ViaProc: Certificate-Producing Unbounded Equivalence Checking for XLS Procs

**Xiaofeng Chen**\
VIATREE Research, VIATREE LLC\
303@viatreebot.com\
ORCID: [0009-0005-5442-505X](https://orcid.org/0009-0005-5442-505X)

## Abstract

Google XLS compiles stateful, channel-communicating processes (*procs*) to hardware. Its optimizer rewrites the
proc IR aggressively, and the only equivalence check XLS ships for procs is bounded: `check_ir_equivalence_main`
requires `--activation_count=N` and compares the first *N* activations. A bug that needs more activations to
show, or that depends on a state that is not reachable in *N* steps, is invisible to it.

We present ViaProc, a translation validator for the XLS proc optimizer that decides equivalence for an
*unbounded* number of activations and never asks to be trusted. When it answers *equivalent* it emits a small
certificate — a bit-level correspondence between the two state spaces, a few range constraints, and an ordered
list of internal correspondence points — that a separate checker of about 600 lines re-validates with two independent
SMT solvers (Z3 and Bitwuzla). When it answers *different* it emits concrete channel inputs and replays them on
XLS's own IR interpreter. The semantics used by the checker is itself differentially tested against that
interpreter.

We ran the tool on every proc that can be extracted from the XLS source tree, before and after the official
optimizer at its default settings and under seven further flag settings (of eight tried): 1619 in-scope pairs. ViaProc proves
1544 of them equivalent for unbounded depth, each with a certificate accepted by both solvers; the remaining
75 pairs, all instances of four designs, are reported as unknown. No pair is found different, so the
evaluation uncovered no optimizer bug. The official bounded check completes its deepest setting (64
activations) on 164 of the same pairs within 60 s per call. On 1014 machine-generated broken variants ViaProc
reports 882 as different — all but 8 confirmed by the official interpreter, among them three whose first
difference lies beyond activation 2000 — proves 44 harmless, and leaves 88 undecided; it never calls
equivalent a variant that the official tools refute. Validating the optimizer pass by pass yields a complete,
independently checked chain of per-pass certificates for 400 of 461 designs; no pass is found to change
behaviour, and the chains decide no design that the direct proof leaves open.

## 1. Introduction

A proc in XLS is a state machine: on every *activation* it reads its state, may receive on input channels, may
send on output channels, and computes its next state. The optimizer (`opt_main`) is free to re-encode state,
narrow bit widths, split or merge state elements, unroll loops, inline functions and restructure arithmetic,
as long as the observable channel behaviour is preserved.

For pure functions XLS can prove this preservation with an SMT solver. For procs the shipped tool unrolls a
fixed number of activations. That is a sound way to *find* shallow differences and an unsound way to *rule out*
differences: the answer "equivalent" only means "no difference in the first *N* activations".

The gap matters for exactly the designs where procs are used: counters that take thousands of activations to
wrap, memories whose interesting states need a specific write history, FSMs whose rare states guard a
different datapath. Closing it requires an inductive argument — an invariant relating the two state spaces —
and inductive arguments produced by heuristic search are precisely the kind of result one should not accept
without evidence.

ViaProc is built around that observation:

- **The search is untrusted.** It guesses a relation from simulation, repairs it with solver counterexamples,
  and may be arbitrarily wrong; a wrong guess can only lead to `UNKNOWN`.
- **The evidence is small and explicit.** A certificate is a JSON file listing, for every state bit that is not
  free, which constant or which other state bit (possibly complemented) it equals, plus optional per-leaf range
  constraints and an ordered list of "node *x* in the optimized proc equals node *y* in the original proc".
- **The checker is separate and does not share the search code.** It depends only on the IR parser and the
  one-activation semantics, builds a handful of quantifier-free bit-vector queries, and requires each of them to
  be `unsat` in both Z3 and Bitwuzla.
- **Negative answers are replayed on the reference implementation.** A reported difference is a set of channel
  input queues that makes XLS's own `eval_proc_main` produce different outputs for the two IR files.
- **The semantics is tested, not assumed.** The same one-activation semantics, run concretely, is compared
  against `eval_proc_main` on random input queues for every IR file in the corpus.

Contributions:

1. An unbounded equivalence checker for XLS procs before/after optimization, covering state re-encoding,
   width narrowing, state splitting, arrays, and function-level restructuring.
2. A certificate format and an independent dual-solver checker, with a short soundness argument (Section 4).
3. Two techniques that made real designs go through: *substitution-form* certificates, and *ordered internal
   correspondence points* that are individually cheap for both solvers (Section 5).
4. A benchmark of real optimizer input/output pairs built from the XLS example and module tree, named by
   upstream path, together with scripts that compare against the official bounded check and inject mutants
   (Section 7).

## 2. Background: XLS procs and the official check

An XLS IR package contains functions and procs. A proc has a list of state elements (bit vectors, tuples,
arrays) with initial values and a body of dataflow nodes. `receive` nodes read from a channel, optionally
guarded by a predicate and optionally non-blocking (then they also yield a *valid* bit); `send` nodes write to a
channel, optionally guarded; `next_value` nodes assign the next state, optionally guarded. One evaluation of the
body is an *activation*.

`check_ir_equivalence_main a.ir b.ir --activation_count=N` unrolls both procs *N* times from their initial
states and asks an SMT solver whether the send outputs can differ. `N` is mandatory for procs; there is no
unbounded mode. The check does not compare whether a conditional receive consumed its input.

## 3. What "equivalent" means here

We keep the official notion and add one observation.

**Environment.** In every activation each input channel offers an arbitrary data value. If the channel has a
non-blocking receive, an arbitrary 1-bit *valid* is offered as well. A blocking receive always gets data: stalls
caused by waiting for data are outside the model (Section 8).

**Observation of one activation.** For every output channel: whether a send fired, and the data if it did. For
every input channel (unless `--no-recv` is given): whether the offered value was consumed. The second part is
not checked by the official tool; without it, an optimized proc that silently swallows or leaves an input would
be called equivalent.

**Assertions.** Three modes: `ignore` (assertions do not participate; this matches the official tool),
`assume` (compare only activations in which the assertions of both sides hold), `strict` (both sides must also
agree on whether their assertions hold).

**Equivalence.** Procs A and B are equivalent if, from their initial states, for every sequence of environment
choices, the observations of A and B are equal in every activation. No bound on the length of the sequence.

**Modelling assumption.** The one-activation semantics assumes that within one activation no channel is
received or sent twice and no state element is written by two `next_value` nodes at once. The tool tries to
prove this (`conflict_free`); when it cannot, the verdict is reported with that caveat, and such pairs are
listed separately in the results.

## 4. Certificates and how they are checked

Flatten all state elements of both procs into a list of bit-vector *leaves*. A certificate contains:

- `map` — for some leaves, a concatenation of *pieces*; a piece is a constant, or a bit range of some leaf,
  optionally complemented. Leaves not listed map to themselves. Call the induced function on joint states *f*.
- `side` — constraints on leaves: membership in a small set of values; an unsigned upper bound; or a
  *conditional equality* "whenever leaf *g* takes one of these values, leaf *x* equals leaf *y*", which expresses
  an equality that holds only in some phases of a state machine. Call their conjunction *Q*.
- `lemmas` — an ordered list of pairs (node in A, node in B), including nodes inside invoked functions and
  unrolled loop bodies, addressed by call path.

The invariant denoted by a certificate is **Inv(s) := f(s) = s ∧ Q(s)**.

The checker introduces one free variable per leaf, *u*, sets *s = f(u)*, symbolically evaluates one activation
of each proc from *s* under a shared fresh environment, obtaining next state *n* and the observations, and
emits the following obligations. Each must be unsatisfiable.

| name | formula | meaning |
|---|---|---|
| `init` | ¬Inv(initial state) | the initial state satisfies the invariant |
| `lemma:i` | Q(s) ∧ B-node ≠ A-node | the *i*-th internal correspondence holds |
| `step` | Q(s) ∧ premise ∧ ¬Inv(n) | the invariant is preserved |
| `prop` | Q(s) ∧ ¬property | observations agree in this activation |
| `conflict` | Q(s) ∧ premise ∧ conflict | the modelling assumption of Section 3 holds |

`premise` is *true* in `ignore` mode and "all assertions of both sides hold" otherwise; `property` is equality
of observations, weakened or strengthened according to the assertion mode.

**Why substitution form is sound.** Every state with Inv(s) satisfies f(s) = s, so choosing *u = s* covers it.
States f(u) that do not satisfy Inv are merely extra cases the checker also proves. The benefit is practical:
state bits that the certificate claims equal are literally the same solver variable, so most of the two cones
of logic are syntactically identical before the solver starts.

**Why lemmas are sound.** While evaluating B, when the checker reaches a node named in the list it first emits
`lemma:i` (using B's value as computed so far) and then replaces that value by A's expression. By induction on
the list order: `lemma:1` contains no replacement; `lemma:i` contains only replacements justified by lemmas
1..i−1, which hold under Q(s), the same hypothesis under which `lemma:i` is stated. After all lemmas are
discharged, the expressions used in `step`, `prop` and `conflict` are equal to the unreplaced ones under Q(s),
and all three carry Q(s) as a hypothesis. A lemma naming a missing node, a shape mismatch, or a duplicate makes
the certificate invalid.

**Verdict levels.** `all`: every obligation is `unsat` in both solvers. `some`: every obligation is `unsat` in
at least one solver and none is `sat`. Any `sat` rejects the certificate. Z3 is driven through its API; Bitwuzla
receives the same obligation re-parsed from SMT-LIB text, so the two paths share only the term construction.
`--dump-smt` writes each obligation as a standalone SMT-LIB file for any third solver; the logic is `QF_BV`, or
`QF_AUFBV` when one of the two extensions below is in use.

**Large arrays.** A memory of a thousand words is a thousand leaves, and obligations that enumerate them grow
with the memory. The certificate format does not change for such designs — `map` still has one entry per
element — but the checker recognises two patterns over state arrays of at least 64 bit-vector elements and then
represents the whole array by one array variable of the solver: (1) every element of array *F* is mapped to
exactly the same-index element of an array *G* of the same shape, and no element of *F* or *G* is otherwise
constrained; (2) no element of the array occurs in `map` or `side`. In case (1) *F* and *G* are the same
variable *U* in *s*, and the corresponding part of `step` asks whether some in-range index *k* has
*F′[k] ≠ G′[k]*, with *k* a fresh variable. That is the element-wise obligation stated once. The index sort of
*U* is rounded up to a power of two; the surplus cells are never touched, because in the IR semantics an
out-of-range read returns the last real element and an out-of-range write has no effect. Every pair of real
arrays that agree element-wise can therefore be extended to one *U*, so no state satisfying Inv is lost, and
the surplus cells cannot influence any real element or any observation. Arrays that fit neither pattern are
expanded as before, and `init` is always checked element by element.

**Two optional flags.** A certificate may carry `canon` and `uf`. Neither adds an assumption; they select how
the checker writes terms. With `canon`, the operands of commutative operators (add, multiply, and, or, xor,
equality) are put in a fixed order, which changes no value. With `uf`, every multiplication, division and
remainder whose operands are both non-constant and at least 8 bits wide is written as an application of an
uninterpreted function shared by both procs, multiplication as *f*(min(*a*,*b*), max(*a*,*b*)). The real
operator is one interpretation of *f* (for multiplication because it is commutative), so any assignment
satisfying an exact obligation also satisfies its abstracted form: if the abstracted obligation is `unsat`, so
is the exact one. A certificate that asks for `uf` without needing it can only fail to check.

**Trusted base.** The checker (`check.py`), the IR parser (`ir.py`), the one-activation semantics (`sem.py`),
and the disjunction of the two solvers' soundness; for chains (Section 6) additionally the 50-line chain
checker. The search code is not in it.

**Validating the semantics.** The checker is only as good as `sem.py`. The same code runs with a concrete back
end (Python integers) and a symbolic back end (solver terms). For every IR file of the corpus — unoptimized and
optimized — we generate random input queues, run our concrete semantics and the official interpreter, and
compare the per-channel output sequences. Results are in Section 7.2. Counterexamples-to-induction are
additionally recomputed concretely on every refinement step, which would expose a disagreement between the two
back ends as an internal error.

## 5. Finding certificates

**Candidate relation from simulation.** Both procs are simulated jointly on random environments. For every
state bit we keep its value sequence over all sampled states. Bits whose sequence is constant become constant
pieces; bits with identical sequences are merged into a class represented by the first member; identical up to
complement is recorded with the complement flag. Consecutive bits with the same target are merged into ranges.
The initial state is always the first sample, which fixes polarities.

**Refinement.** With the candidate *f*, *Q* we ask whether some state f(u) with Q steps to a state violating
the candidate. A model is a counterexample-to-induction; we do not trust the solver's successor state but
recompute it with the concrete simulator (which doubles as a cross-check of the symbolic semantics), run a
short random burst from it, add all visited states as samples, and re-derive the classes. Classes only split,
so the loop terminates. The per-round counterexample quota doubles while rounds keep exhausting it.

**Arrays.** Random simulation seldom touches every element of a memory, so untouched elements look constant and
would have to be corrected one element-bit at a time. For every family of leaves that are elements of the same
array, and every bit position, we look for a single relation form that is consistent with the samples for *all*
elements — "equals the same bit of the same-index element of that other array" is tried first — and apply it
uniformly; if none exists but some element's bit is unconstrained, all elements' bits are made unconstrained.
References into a generalized array are then re-resolved in leaf order, so that a peer array keeps pointing at
the element it tracks rather than at a stale class representative. If the generalized relation turns out too
weak to imply the property, the prover retries once without generalization in the remaining time.

**Internal correspondence points.** Real designs put multipliers, floating-point units or cipher rounds between
state and outputs; `step` and `prop` as monolithic queries then time out even when the state relation is
right. During simulation we also record the value of every internal node of both procs (including nodes inside
functions and loop iterations). B-nodes whose value sequence matches an A-node become candidates. While
building B's symbolic expressions we try to prove each candidate equal to its A partner — first without Q
(cacheable forever), then with Q — and on success continue with A's expression in place of B's. By default a
lemma is adopted only if *both* solvers prove it within a short per-lemma budget, because the certificate is
only as checkable as its hardest lemma: we observed lemmas that Bitwuzla proves in milliseconds and Z3 not
within minutes, which would cap the certificate at level `some`.

**Whole arrays.** The element-wise treatment above still builds one term per element. State arrays of at least
64 bit-vector elements are therefore kept as single solver arrays during the search as well: if, in all
samples, such an array of B agrees element-wise with a same-shaped array of A, the candidate is "equal as a
whole", and its preservation is checked through one fresh index as in Section 4. If no certificate is found
this way the prover retries once with all arrays expanded. The emitted certificate is in the ordinary
element-wise format either way.

**Second round.** If the first round ends without a certificate and the difference search below also finds
nothing, the prover is run once more with a fresh time budget of the same size and four additions:
(i) commutative operands are put in a fixed order, so that operand swaps made by the optimizer disappear
syntactically (`canon`); (ii) conditional equalities are added to the candidate language — for a leaf *g* with
few sampled values and same-width leaves *x* of A and *y* of B, "*g* ∈ *V* ⇒ *x* = *y*", where *V* is the
set of values of *g* under which *x* and *y* agreed in every sample; (iii) when the solver refutes a correspondence-point candidate, the refuting
assignment is added to the samples if it satisfies *Q*, which removes every other candidate it distinguishes
at once; (iv) if the design contains multiplication or division, half of the budget is first spent with those
operators uninterpreted (`uf`), and the rest with the exact semantics. The first round is not affected: a pair
it proves never reaches the second round, and its certificate is the one the tool would produce with the
second round switched off (Section 7.1 reports a byte-for-byte comparison). The second round is aimed at
pairs harder than those the first round decides; on the corpora of Section 7 it decided no additional pair
(Section 7.3), and it is described here for completeness.

**Finding differences.** Before proving, a bounded random search with pre-loaded input queues looks for a
difference cheaply. If no certificate is found, long random runs (256, 2048 and 16384 activations) and then
a BMC from the initial states (activation by activation, with
the environment constrained to be realizable by pre-loaded FIFO queues) searches for one. Any difference is
first reproduced on our concrete simulator and then handed to `eval_proc_main`.

## 6. Pass-by-pass validation

The optimizer is a pipeline of passes, and `opt_main --ir_dump_path=DIR` writes the IR after every pass
invocation. `viaproc steps raw.ir` runs the optimizer this way, orders the dumps by their sequence number,
drops every dump whose text equals that of its predecessor — the file names carry a changed/unchanged marker,
which we do not rely on — and treats each remaining consecutive pair as one *step*. On the designs of
Section 7 a run writes between 829 and 2008 dumps, of which between 4 and 344 are distinct (median 12 for
the package corpus and 122 for the proc corpus). Every step is an ordinary pair: it goes through the
difference search, the prover and the certificate check of Sections 4 and 5, and its certificate is an
ordinary certificate. If an intermediate IR uses a construct outside the supported subset, it is skipped and
its two neighbouring steps are proved as one.

The output is a *chain*: the distinct IR files with their SHA-256 digests, and one certificate per step.
`viaproc check-steps` validates a chain without the search code. It checks that (1) every IR file matches its
recorded digest; (2) the steps are contiguous, start at the input and end at the optimizer's final output;
(3) every certificate names exactly the two files of its step and uses the comparison mode of the chain;
(4) every certificate passes the checker of Section 4. Given the original pair as well, it checks that the two
ends of the chain are those files. Equivalence in the sense of Section 3 is transitive in the `ignore` and
`strict` modes, since the observation of each activation is a function of the environment choices; a valid
chain therefore establishes equivalence of its two ends. In `assume` mode each step would assume a different
set of assertions and the argument fails, so chains are not offered for it.

Chains serve two purposes. A step that differs names the pass that introduced the difference. And a pair
whose direct proof needs a relation the search cannot find may decompose into steps that each need only a
simple one.

## 7. Evaluation

All numbers in this section are produced by `scripts/paper_tables.py` from the raw run records, and the
tables below are copied in from its output (`paper/eval-tables.md`) by `scripts/paper_splice.py`. The complete
tables, including the per-pair lists that are only summarized here, are in that file.

### 7.1 Setup

**Corpora.** Every pair is a real input and a real output of the official optimizer; no IR was edited by hand.

- *package*: every DSLX file under `examples`, `modules` and `dslx/tests` of the XLS source tree that contains
  a proc was converted to IR with the official tools and optimized with `opt_main` at default settings. Of 162
  candidate procs, 131 convert and optimize successfully.
- *proc*: most of those packages contain several procs wired together, which is outside the scope of the tool
  (Section 8). Each leaf proc was extracted into a package of its own and given to `opt_main` again: 406 pairs.
- *variant*: the unoptimized IR of the first two corpora was optimized under eight further flag settings
  (`--opt_level=1`, `--opt_level=2`, context narrowing, best-case-throughput optimization, forced resource
  sharing, array-index-to-select conversion, and two thresholds for splitting next-value selects). A result is
  kept when `opt_main` succeeds and its output differs from the default output and from the earlier variants of
  the same design: 1161 pairs, from seven of the eight settings.

**Machine and budgets.** One laptop (Intel Core Ultra 7 256V, 8 cores) running Ubuntu 24.04 under WSL2 with
7.7 GB of memory and 2 GB of swap. A proof attempt gets 300 s; the second round of Section 5, when it runs,
gets another 300 s; a single solver query is cut off after 30 s. The official bounded check is run on every
in-scope pair with `--activation_count` 1, 2, 4, …, 64 and 60 s per call, stopping at the first call that
does not answer "equivalent".

**Times are wall-clock times under load.** The runs used five worker processes for ordinary pairs and two for
a fixed list of 27 heavy designs (those that a preliminary run left undecided or that took more than 60 s),
each of which needs 2–3 GB; the mutant runs of Section 7.5 overlapped with them, and the pass-by-pass runs
of Section 7.6 used up to six workers, part of the time alongside the verdict runs. All reported times
therefore include contention for cores and memory.
They are upper bounds for an idle machine, not CPU times.

**Two passes.** The verdict runs were made with two builds of the tool. The first pass covered all pairs
outside the heavy list with a build that did not yet have the whole-array handling of Section 4 and the
second round of Section 5. The final build then re-ran every pair that the first pass had left undecided,
every pair with a state array of 64 or more elements, and all heavy pairs. For pairs without such arrays, the
first round of the final build is meant to behave exactly like the first build. We tested this by proving 99
first-pass pairs again with the final build (sampled evenly from the package and proc pairs proved within
3 s): all 99 certificates are identical byte for byte. Independently of that, once the runs were finished, every
certificate behind an `EQUIVALENT` verdict of Section 7.3 (1758 certificates, 1544 for the `ignore` mode and
214 for the `strict` mode) was validated again with the checker of the final build: all 1758 are accepted by
both solvers. The comparison with the official interpreter of Section 7.2 was likewise made with the final
build.

### 7.2 The semantics against the official interpreter

For every IR file with a single proc — unoptimized and optimized counted separately — three or four
independently drawn sets of input queues were run for ten activations on our concrete semantics and on
`eval_proc_main`, and the output sequence of every channel was compared.

<!-- table 1 -->

| corpus | IR files | outputs identical | operation not modelled | mismatch | other |
|---|---|---|---|---|---|
| package | 112 | 110 | 2 | 0 | 0 |
| proc | 812 | 812 | 0 | 0 | 0 |
| variant | 2322 | 2316 | 6 | 0 | 0 |

<!-- /table -->

No file shows a mismatch. The files in the fourth column belong to procs that declare channels or instantiate
other procs; the IR reader rejects them and the pairs are counted as out of scope below.

### 7.3 Verdicts on optimizer input/output pairs

Assertions ignored (the notion of the official check). *checked by both* means that every obligation of the
certificate is `unsat` in Z3 and in Bitwuzla; *by one*, that one of the two timed out on some obligation.
Times are in seconds, over the `EQUIVALENT` pairs: *prove* is the search for the certificate, *check* the
independent certificate check.

<!-- table 2 transposed -->

|  | package | proc | variant |
|---|---|---|---|
| pairs | 131 | 406 | 1161 |
| out of scope | 76 | 0 | 3 |
| in scope | 55 | 406 | 1158 |
| EQUIVALENT | 52 | 394 | 1098 |
| checked by both | 52 | 394 | 1098 |
| by one | 0 | 0 | 0 |
| DIFFERENT | 0 | 0 | 0 |
| UNKNOWN | 3 | 12 | 60 |
| ERROR | 0 | 0 | 0 |
| prove med | 0.24 | 2.41 | 3.70 |
| prove max | 147 | 152 | 154 |
| check med | 0.02 | 0.28 | 0.23 |
| check max | 58.91 | 133 | 224 |

<!-- /table -->

Every pair that is in scope and not listed as `UNKNOWN` was proved equivalent for an unbounded number of
activations, and every one of these certificates was accepted by the independent checker with both solvers.
No pair was found different: **this evaluation did not uncover an optimizer bug.** All out-of-scope pairs are
procs that declare channels or instantiate other procs.

All certificates were found in the first round. On these corpora the second round (fixed operand order,
conditional equalities, uninterpreted multiplication) did not decide a single additional pair.

*What was not decided.* The `UNKNOWN` pairs are four designs, each appearing several times because it is
instantiated inside larger modules and again under different optimizer settings:

| design | state bits before → after | undecided pairs (package / proc / variant) |
|---|---|---|
| AES counter mode (`aes_ctr`) | 515 → 451 | 1 / 1 / 8 |
| GHASH (`ghash`) | 354 → 354 | 1 / 1 / 8 |
| zstd Huffman decoder (`HuffmanDecoder`) | 5751 → 11500 | 1 / 3 / 16 |
| zstd raw Huffman weights decoder (`HuffmanRawWeightsDecoder`, two parameterizations) | 187 → 272, 219 → 288 | 0 / 7 / 28 |

For all of them the refinement loop of Section 5 did not reach a fixpoint: solver queries time out, in the
first round and again in the second, after 740–925 s in total. We do not know whether a certificate in our
relation language exists for these pairs.

With assertions compared (`strict` mode, only pairs whose unoptimized IR contains an assertion), the
undecided pairs are the two Huffman designs of the table above; the two AES designs contain no assertion:

<!-- table 3 transposed -->

|  | package | proc |
|---|---|---|
| pairs | 50 | 207 |
| out of scope | 32 | 0 |
| in scope | 18 | 207 |
| EQUIVALENT | 17 | 197 |
| checked by both | 17 | 197 |
| by one | 0 | 0 |
| DIFFERENT | 0 | 0 |
| UNKNOWN | 1 | 10 |
| ERROR | 0 | 0 |
| prove med | 3.66 | 3.18 |
| prove max | 145 | 145 |
| check med | 0.07 | 0.30 |
| check max | 75.23 | 69.67 |

<!-- /table -->

### 7.4 The official bounded check on the same pairs

*no difference up to 64* counts the pairs on which the official check answers "equivalent" at all seven
depths; *both*, those among them that ViaProc proves for unbounded depth. Times are in seconds per pair, for
the official check summed over the depths it ran.

<!-- table 6 transposed -->

|  | package | proc | variant |
|---|---|---|---|
| pairs | 55 | 406 | 1158 |
| no difference up to 64 | 32 | 79 | 53 |
| different | 0 | 0 | 0 |
| timeout | 10 | 197 | 671 |
| tool error | 13 | 130 | 434 |
| ViaProc EQUIVALENT (unbounded) | 52 | 394 | 1098 |
| both | 32 | 79 | 53 |
| official med | 0.17 | 4.81 | 60.91 |
| official max | 120 | 129 | 157 |
| ViaProc med | 0.33 | 3.34 | 4.94 |
| ViaProc max | 835 | 810 | 923 |

<!-- /table -->

The bounded check completes all seven depths on 164 of the 1619 in-scope pairs; ViaProc proves every
one of those for unbounded depth. On the others it either exceeds 60 s at some depth — often already at 4 or
8 activations — or stops with a tool error. 568 of the 577 errors are `UNIMPLEMENTED: no IR-to-Z3
conversion for trace nodes`: the official check cannot translate procs that contain `trace` operations. The
remaining 9 are internal errors raised at `xls/ir/proc_testutils.cc:520`. It reports no pair as different.

Verdicts on the variant corpus by optimizer setting (`o1`, `o2`: `--opt_level`; `ctx`: context narrowing;
`thr`: best-case throughput; `rs`: forced resource sharing; `sel8`: array index to select; `split0`:
next-value select splitting):

<!-- table 7 -->

| setting | pairs | out of scope | EQUIVALENT | DIFFERENT | UNKNOWN | ERROR |
|---|---|---|---|---|---|---|
| ctx | 37 | 0 | 37 | 0 | 0 | 0 |
| o1 | 366 | 1 | 350 | 0 | 15 | 0 |
| o2 | 310 | 1 | 294 | 0 | 15 | 0 |
| rs | 161 | 0 | 146 | 0 | 15 | 0 |
| sel8 | 23 | 0 | 23 | 0 | 0 | 0 |
| split0 | 249 | 1 | 233 | 0 | 15 | 0 |
| thr | 15 | 0 | 15 | 0 | 0 | 0 |

<!-- /table -->

### 7.5 Machine-generated broken variants

To see whether the tool notices wrong optimizations, the optimized IR of each package and proc pair was
mutated in up to five places, one mutation per mutant: one bit of a literal flipped (*lit*), an operator
replaced by another (*op*), the first two operands of a node swapped (*swap*), two adjacent cases of a select
swapped (*cases*), or the lowest bit of an initial state value flipped (*init*). Mutants that the official
tools reject as malformed are discarded (*valid* counts the rest). Each remaining mutant is compared with the *unoptimized* IR, with
assertions ignored, and is also given to the bounded check.

<!-- table 8 transposed -->

|  | package | proc |
|---|---|---|
| generated | 143 | 1772 |
| valid | 83 | 931 |
| DIFFERENT | 65 | 817 |
| replay confirmed | 63 | 811 |
| replay aborts on an assertion in both | 2 | 6 |
| official N≤64 also different | 57 | 803 |
| official N≤64 saw nothing | 0 | 3 |
| EQUIVALENT | 10 | 34 |
| checked by both | 10 | 34 |
| UNKNOWN | 8 | 80 |
| ERROR | 0 | 0 |
| contradictions | 0 | 0 |

<!-- /table -->

*Differences.* Every `DIFFERENT` verdict comes with input queues, and these were replayed on `eval_proc_main`.
The replay shows the difference for all but 8 mutants. In those 8, an assertion fails in both files
before the differing output and the interpreter stops; the verdict is correct for the `ignore` notion, which
disregards assertions, but the interpreter cannot confirm it, and we do not count it as confirmed. We ran
these 8 again in `assume` mode, which compares only activations in which the assertions hold: 3 are then
`EQUIVALENT` with a certificate (the mutant differs only on inputs that violate an assertion), 4 are
`DIFFERENT` with a new counterexample that the interpreter confirms, and 1 is `UNKNOWN`.

*Depth.* Three mutants of two delay-line procs pass the bounded check at every depth up to 64; ViaProc
finds their first difference at activation 2046, 2047 and 2048, and the replay confirms each.

*Mutants without effect.* 44 mutants are `EQUIVALENT`: the mutation changes nothing observable (for
example a literal in logic that the optimizer could have removed). Each has a certificate checked by both
solvers.

*Undecided.* 88 mutants are undecided. For 84 of them the tool found an inductive relation that does not
imply equal observations, and no counterexample: 59 are changed initial values and 25 are changed literals,
mostly in the AXI reader and AXI stream procs of the zstd module. The other 4 are changed initial values of
`aes_ctr` and `ghash`, whose unmutated pairs are undecided as well. The bounded check does not separate the
88 either (it answers "equivalent up to 64" for 9 and times out for the rest). Such a mutant is either
different only in states that the difference search did not reach, or equivalent by an invariant outside the
relation language; we cannot tell which, and report them as undecided.

In no case does the bounded check report a difference for a mutant that ViaProc calls equivalent.

### 7.6 Pass-by-pass validation

`viaproc steps` was run on every design of the package and proc corpora with 60 s per proof attempt and
1500 s per design, and every chain that was fully proved was then validated with `viaproc check-steps`.

<!-- table 12 transposed -->

|  | package | proc |
|---|---|---|
| designs | 131 | 406 |
| out of scope | 76 | 0 |
| run | 55 | 406 |
| steps tried | 1480 | 34616 |
| steps EQUIVALENT | 1465 | 34563 |
| steps DIFFERENT | 0 | 0 |
| steps tried, undecided | 15 | 53 |
| steps not tried | 1283 | 7335 |
| chains fully proved | 47 | 353 |
| chain re-checked | 47 | 353 |
| by both solvers | 47 | 353 |
| end = corpus opt.ir | 47 | 353 |
| steps per proved chain med | 10.00 | 85.00 |
| max | 142 | 205 |
| errors | 0 | 0 |
| step med | 4.16 | 2.77 |
| step max | 375 | 465 |
| design med | 6.43 | 224 |
| design max | 1768 | 1719 |

<!-- /table -->

No step was found different. Of 36096 steps tried, 36028 were proved and 68 were left undecided; 8618
further steps were not reached before the design budget ended. 400 of the 461 chains were fully proved.
Every fully proved chain passes the independent chain check with both solvers, and its last IR is
byte-identical to the optimized IR of the corpus, so the chain certifies the same pair as Section 7.3 by a
second route.

The 61 chains that were not fully proved (listed one by one in `paper/eval-tables.md`) fall into three groups.

1. *Design budget, 43 chains.* Every step that was tried is proved, but the 1500 s end before the chain does:
   these chains have one to three hundred steps, and a step costs several seconds under load.
2. *Merged steps, 5 chains.* After the `non_synth_separation` pass the dumps contain a construct the IR
   reader does not accept, until a later pass removes it again. These dumps are skipped and the 89 passes in
   between become one step, which is as hard as a whole pair; the tool spent about 195 s on it without a
   verdict. All five are nodes of a 4×4 matrix multiplier.
3. *Hard single steps, 13 chains.* At least one step that consists of a single pass is undecided. For
   `aes_ctr` and the zstd `HuffmanDecoder` this is already the first step, and every further step that was
   tried: steps in which a pass such as dead-code elimination changes very little are left undecided after
   230–460 s each. For `ghash` three of the first fourteen steps are undecided. The remaining cases are one
   `bitslice_simp` or `dce` step each in a matrix-multiplier element, a Huffman FSE decoder and a
   floating-point multiply-add, and the first steps of a Huffman code builder.

Five chains were run again with a larger design budget (7200 s, and 14400 s for the raw Huffman weights
decoder). Two processing elements of the matrix multiplier then show group 2 exactly: 126 of 127 steps are
proved and the one merged step, of 85 passes, is not. `DecoderMux` gets through all of its 97 steps; 82 are
proved and 15 single-pass steps are not. For `aes_ctr` 21 steps were tried and none was decided. The raw
Huffman weights decoder, whose chains all ran out of budget in the default setting, proves its first 112
steps; the merged step that follows (189 passes) and the 22 single-pass steps after it are undecided.

Two conclusions follow. First, no design whose whole pair is `UNKNOWN` in Section 7.3 has a fully proved
chain, under either budget: on these corpora the decomposition did not decide anything that the direct proof
could not. For `aes_ctr` and `HuffmanDecoder` the chains show why: the obstacle is not the distance between
the unoptimized and the optimized IR, since the refinement loop fails just the same on two almost identical
versions of the design. Second, 46 designs that are proved directly do not finish as chains, because a chain
pays the fixed cost of a proof once per step. What chains add here is a second, independent route to the
same verdict for 400 designs and — had a step been different — the name of the pass.

*Tampering.* With the final build, two chains were generated again (`examples.memory_proc--Memory`, 18 steps,
and `examples.proc_iota--producer`, 11 steps) and each was modified in five ways: an intermediate IR edited;
the IR edited and its recorded digest updated to match; a certificate replaced by that of another step; a
step removed; a false relation inserted into a certificate (one state component declared constant, once as
zero and once as all ones). `check-steps` accepts both unmodified chains and rejects every modified one: the
first by the digest of the IR file, the second and third because the digests recorded in the certificate do
not match the two files of the step, the fourth because the steps are no longer contiguous, and the fifth
because the certificate fails its check. The test is `scripts/tamper_chain.py`.

### 7.7 Summary of what is and is not shown

- Shown: for 1544 of 1619 in-scope optimizer input/output pairs, unbounded equivalence with a certificate
  accepted by two solvers; agreement of the semantics with the official interpreter on every tested file; no
  wrong `EQUIVALENT` on any mutant that the official tools can refute; for 400 designs, a second proof as a
  chain of per-pass certificates.
- Not shown: anything about the 79 out-of-scope pairs; the 75 undecided pairs of four designs; the
  88 undecided mutants. No optimizer bug was found, so the evaluation demonstrates the method on correct
  optimizations and on injected faults only.

## 8. Limitations

- Stalls are not modelled: a blocking receive always succeeds. Two procs that differ only in *when* they block
  are outside the notion of equivalence used here (and by the official tool).
- One proc per IR file. Packages with several procs are handled by extracting each leaf proc into its own
  package and re-running the official optimizer on it; procs that declare channels or instantiate other procs
  are out of scope.
- The relation language is bit-level equalities, complements, constants, per-leaf ranges and equalities
  conditional on one leaf. Invariants that need arithmetic between leaves (e.g. `a = b + 1`) are not
  expressible; such pairs end as `UNKNOWN`.
- Internal correspondence points pair nodes with identical sampled values only. When the optimizer duplicates
  an operator and selects between the copies, pairing fails and the solvers must do the work. When thousands
  of nodes share a sampled value sequence, discharging the candidates one by one can exhaust the budget.
- Whole-array handling covers bit-vector arrays that are equal as a whole to an array of the other proc, or
  unconstrained. A memory that the optimizer re-packs into a different shape is expanded element by element.
- The differential test of Section 7.2 runs ten activations per input set; agreement of our semantics with
  the official interpreter on longer runs is not tested systematically.
- `UNKNOWN` is a real outcome and is reported as such, with the reason.

## 9. Related work

Citations are keys into `paper/viaproc.bib`; every entry there was checked against the publisher record.

Translation validation checks each run of a compiler instead of the compiler itself [@pnueli98tv; @necula00tv];
Alive2 applies it to LLVM with bounded loops [@lopes21alive2]. Verified HLS [@herklotz21vericert] and verified
compilers [@leroy09compcert] take the opposite route of proving the compiler once.

For hardware compilers, translation validation has been applied to an application-to-CGRA flow with static
schedules [@melchert25acceltv] and to an asynchronous dataflow compiler [@lin24dataflowtv]. For
latency-insensitive dataflow circuits, rewrites have been verified by model checking a miter of the two
circuits [@elakhras25rewrites], and inductive invariants have been generated automatically to scale their
verification [@xu23invariants]. Kubavat validates each output of a SystemVerilog-to-SystemC converter by
reading the generated C++ with the meaning C++ and SystemC give it and proving it equivalent to a netlist of
the source with one inductive step over registers matched one to one by name; a pair on which that step fails
goes to a bounded check, which is not counted as a proof [@kubavat26svcc]. EquivFusion lowers PyTorch, C/C++,
Chisel, Verilog and gate-level netlists through MLIR into one representation and exports a miter of two
designs to SMT-LIB, BTOR2 or AIGER; it is aimed at datapath-intensive designs, and sequential designs are
unrolled over a chosen number of clock cycles [@zhu26equivfusion]. ViaProc addresses a different object — XLS
procs under the activation semantics of the XLS IR [@xls] — and its output is a certificate that a separate
checker validates.

Sequential equivalence checking by signal correspondence [@eijk00seqec] computes the greatest inductive set of
candidate register and signal equivalences from simulation classes; our refinement loop is the same fixpoint at
the level of XLS state bits, with solver models replaced by concretely recomputed successors. Internal
equivalence points go back to combinational equivalence checking with cut points [@kuehlmann97cuts]. Here the
equivalences are made part of an ordered, independently checked certificate rather than an internal solver
optimisation.

Certifying model checkers emit inductive invariants that a small checker validates [@yu19certifying].
Seufert and Scholl build a certifying sequential equivalence checker for bit-level circuits that were retimed
and resynthesized: IC3 is given signal correspondences suggested by simulation as speculated invariants, and
the inductive invariant it ends with is validated by an independent checker, Certifaiger [@seufert26sweep].
Our certificates follow the same discipline for a two-design relational property at the word level of a
compiler IR, and require agreement of two SMT solvers, Z3 [@moura08z3] and Bitwuzla [@niemetz23bitwuzla].

Four pieces of work are close to ours in subject. Cheng and Zhang check a scheduled XLS IR against the RTL
generated from it by symbolic execution over pipeline stages, with the correspondence recorded by
instrumenting code generation [@cheng26seqec]; the pair compared is IR and RTL, not the IR before and after
optimization. The `xlsynth-driver bx-prove-invariant` command proves per-cycle invariants of BX clocked blocks
by k-induction or bounded model checking [@xlsynthcrate]; channel and token operations are not part of BX.
`xlsynth-kind` translates pure step functions `f(input, state) -> (output, state)` written in DSLX or XLS IR
to Lustre and proves observational equivalence of two of them with Kind 2 [@xlsynthkind]; it does not take
procs or channels, and its example pairs are hand-written rather than optimizer inputs and outputs. Azadi et
al. describe an engineering-change-order flow for XLS: a graph-edit-distance diff between the original and the
revised IR is turned into a patch, and the patched IR is checked against the revised IR [@azadi26eco]. For
their five function-based designs that check is made at the IR level with the Z3-based checker that ships with
XLS. For their two proc-based designs they report that this checker could not be applied; the IR-level column
of their Table VIII reads "N/A" for both, and they turn to a commercial RTL equivalence checker, which passed
one of the two and did not finish on the other. An IR-level check of procs that is not bounded by an
activation count is what ViaProc provides for optimizer inputs and outputs; we have not run it on their
patched-versus-revised pairs.

XLS itself ships only the bounded proc check described in Section 2: the help text of
`check_ir_equivalence_main` states that `--activation_count` must be passed when the top is a proc. Recent
changes to the XLS repository (pull requests #4555, #5481 and #5535 of `google/xls`) extend the unrolling of
procs to functions; they remain bounded by a fixed number of activations.

A search on 2026-12-15 in OpenAlex, Crossref, arXiv and GitHub (repositories and the issues of `google/xls`)
and by web search found no published work or public tool that checks channel-communicating XLS procs before
and after optimization for an unbounded number of activations. Google Scholar, DBLP and CNKI could not be
queried directly, so the search is not exhaustive.

## 10. Artifact

The artifact is available at <https://github.com/Eginn-33/viaproc> and archived at Zenodo under DOI
[10.5281/zenodo.25241598](https://doi.org/10.5281/zenodo.25241598).

Repository layout, exact tool versions (XLS release `v0.0.0-11443-g938f98bd2`, source commit `938f98b`,
z3-solver 5.5.0, bitwuzla 0.11.1, Python 3.12), and the commands that regenerate every table are listed in the
README. Each `EQUIVALENT` row has its `cert.json`; each `DIFFERENT` row has its `cex.json`. The raw run
records (`pairs*.jsonl`, `mutants*.jsonl`, `steps*.jsonl`, one JSON object per line) are in the artifact next
to them; `scripts/paper_tables.py` turns them into `paper/eval-tables.md` and `paper/eval-tables.json`, and
`scripts/paper_splice.py` copies the tables of Section 7 from there into this text. `scripts/repro_bundle.sh`
checks an unpacked artifact without repeating the runs: it verifies the files against their digests,
regenerates the tables and compares them byte for byte, re-validates every certificate with the independent
checker, replays every counterexample on `eval_proc_main`, re-proves a sample of pairs from scratch, and, given
the XLS source tree, rebuilds the three corpora and compares them with the bundled ones.

## Data availability

The artifact is available at <https://github.com/Eginn-33/viaproc> and archived at Zenodo under DOI
[10.5281/zenodo.25241598](https://doi.org/10.5281/zenodo.25241598).

## AI usage declaration

Generative AI tools were used under the author's direction for method design, implementation, experiments,
manuscript drafting, literature search and review: Claude Code (Anthropic; models Mythos 5.2 and Haiku 5.5)
and DeepSeek Harness (model glm-5.4). The author defined the research problem and all requirements, decided
the scope and evaluation design at every stage, reviewed every output before release, and takes full
responsibility for the content.
