// Re-encoded: keep the read index and the occupancy count instead of two wide pointers.
proc Top {
  push: chan<bool> in;
  pop: chan<bool> in;
  o: chan<(u5, u4)> out;
  config(push: chan<bool> in, pop: chan<bool> in, o: chan<(u5, u4)> out) { (push, pop, o) }
  init { (u4:0, u5:0) }
  next(st: (u4, u5)) {
    let (rd_idx, occ) = st;
    let (t0, p) = recv(join(), push);
    let (t1, q) = recv(t0, pop);
    let do_push = p && occ != u5:16;
    let do_pop = q && occ != u5:0;
    let occ2 = occ + (if do_push { u5:1 } else { u5:0 }) - (if do_pop { u5:1 } else { u5:0 });
    let rd_idx2 = if do_pop { rd_idx + u4:1 } else { rd_idx };
    send(t1, o, (occ2, rd_idx2));
    (rd_idx2, occ2)
  }
}
