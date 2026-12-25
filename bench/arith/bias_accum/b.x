// Re-encoded: the accumulator register starts at a bias that is removed on output.
proc Top {
  i: chan<u32> in;
  o: chan<u32> out;
  config(i: chan<u32> in, o: chan<u32> out) { (i, o) }
  init { u32:0x1000 }
  next(acc: u32) {
    let (tok, x) = recv(join(), i);
    let acc2 = acc + x;
    send(tok, o, acc2 - u32:0x1000);
    acc2
  }
}
