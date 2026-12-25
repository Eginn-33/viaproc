# order_swap

Two versions of the same two-proc network. `drv_next` sends a request on `c1` and waits for the reply on `c2`;
`echo_next` returns every request. The two versions differ only in the token order inside `drv_next`:
`a.ir` sends before it receives, `b.ir` receives before it sends.

Per activation both versions of `drv_next` make the same observations (same send on `c1`, same receive on
`c2`, same output), so the per-proc certificates hold. In XLS, however, an activation can stop at a blocking
receive, and `b.ir` deadlocks (`eval_proc_main` reports "Proc network is deadlocked") while `a.ir` produces
0, 1, 2, ... . The network check must reject this pair because the order of the channel operations differs;
`scripts/tamper_v2.py order` tests that.
