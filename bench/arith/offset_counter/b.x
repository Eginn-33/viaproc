// Re-encoded: the counter is stored with a constant offset of 7.
proc Top {
  i: chan<u8> in;
  o: chan<u8> out;
  config(i: chan<u8> in, o: chan<u8> out) { (i, o) }
  init { u8:7 }
  next(c7: u8) {
    let (tok, x) = recv(join(), i);
    send(tok, o, x + c7 - u8:7);
    c7 + u8:1
  }
}
