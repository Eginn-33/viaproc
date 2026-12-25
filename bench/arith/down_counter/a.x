// Reference: count up 0..9 and emit a tick on the last step of each period.
proc Top {
  o: chan<bool> out;
  config(o: chan<bool> out) { (o,) }
  init { u8:0 }
  next(c: u8) {
    let last = c == u8:9;
    send(join(), o, last);
    if last { u8:0 } else { c + u8:1 }
  }
}
