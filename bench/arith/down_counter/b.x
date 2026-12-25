// Re-encoded: count down 9..0; the tick fires at 0.
proc Top {
  o: chan<bool> out;
  config(o: chan<bool> out) { (o,) }
  init { u8:9 }
  next(d: u8) {
    let last = d == u8:0;
    send(join(), o, last);
    if last { u8:9 } else { d - u8:1 }
  }
}
