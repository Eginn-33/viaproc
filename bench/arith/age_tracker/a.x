// Reference: a free-running clock and the time of the last event; reports the age of the last event.
proc Top {
  ev: chan<bool> in;
  o: chan<u32> out;
  config(ev: chan<bool> in, o: chan<u32> out) { (ev, o) }
  init { (u32:0, u32:0) }
  next(st: (u32, u32)) {
    let (now, last) = st;
    let (tok, e) = recv(join(), ev);
    let last2 = if e { now } else { last };
    send(tok, o, now - last2);
    (now + u32:1, last2)
  }
}
