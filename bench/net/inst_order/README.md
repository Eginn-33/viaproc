# inst_order

A producer (`prod_next`, sends a counter every activation) and a consumer (`cons_next`, a non-blocking receive
whose valid bit and data are sent out). `a.ir` and `b.ir` differ only in the order of the two
`proc_instantiation` lines. Every proc is identical on both sides, yet `eval_proc_main` prints a different
first output, because the interpreter runs the instances in instantiation order and the non-blocking receive
sees whether the producer has already run. The network check requires the instances in the same order on both
sides and rejects this pair; `scripts/tamper_v2.py order` tests it.
