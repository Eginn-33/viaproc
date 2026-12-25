// Reference: accumulate inputs, report the running sum.
proc Top {
  i: chan<u32> in;
  o: chan<u32> out;
  config(i: chan<u32> in, o: chan<u32> out) { (i, o) }
  init { u32:0 }
  next(acc: u32) {
    let (tok, x) = recv(join(), i);
    let acc2 = acc + x;
    send(tok, o, acc2);
    acc2
  }
}
