// Re-encoded: store the age directly instead of the time stamp.
proc Top {
  ev: chan<bool> in;
  o: chan<u32> out;
  config(ev: chan<bool> in, o: chan<u32> out) { (ev, o) }
  init { (u32:0, u32:0) }
  next(st: (u32, u32)) {
    let (now, age) = st;
    let (tok, e) = recv(join(), ev);
    let age2 = if e { u32:0 } else { age };
    send(tok, o, age2);
    (now + u32:1, age2 + u32:1)
  }
}
