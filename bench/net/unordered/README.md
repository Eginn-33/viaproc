# unordered

Two versions of a two-proc network in which `drv_next` sends on `c1`, receives on `c2` and sends on `_out`
with no token or data dependence between the three operations. In `a.ir` the received value feeds a dead
computation (`and` with 0) that ends in the state update; in `b.ir` it is not used. Every activation makes the
same observations on both sides, and the order relation between the channel operations is empty on both
sides. Yet `eval_proc_main` reports a deadlock for `a.ir` and runs `b.ir`: when operations are unordered, the
interpreter picks an order from the shape of the whole node graph. (Running `opt_main` on `a.ir` removes the
dead `and`, and the optimized network no longer deadlocks.) The network check therefore requires the channel
operations of every proc to be totally ordered and rejects this pair; `scripts/tamper_v2.py order` tests it.
