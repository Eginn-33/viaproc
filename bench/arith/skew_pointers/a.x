// Reference: read and write pointers of a ring of 16 slots (data not modelled); reports occupancy and the
// read pointer. A push is ignored when full, a pop when empty.
proc Top {
  push: chan<bool> in;
  pop: chan<bool> in;
  o: chan<(u5, u4)> out;
  config(push: chan<bool> in, pop: chan<bool> in, o: chan<(u5, u4)> out) { (push, pop, o) }
  init { (u4:0, u5:0, u5:0) }
  next(st: (u4, u5, u5)) {
    let (rd_idx, rd, wr) = st;
    let (t0, p) = recv(join(), push);
    let (t1, q) = recv(t0, pop);
    let occ = wr - rd;
    let do_push = p && occ != u5:16;
    let do_pop = q && occ != u5:0;
    let wr2 = if do_push { wr + u5:1 } else { wr };
    let rd2 = if do_pop { rd + u5:1 } else { rd };
    let rd_idx2 = if do_pop { rd_idx + u4:1 } else { rd_idx };
    send(t1, o, (wr2 - rd2, rd_idx2));
    (rd_idx2, rd2, wr2)
  }
}
