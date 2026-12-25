// Reference: a running counter added to every input word.
proc Top {
  i: chan<u8> in;
  o: chan<u8> out;
  config(i: chan<u8> in, o: chan<u8> out) { (i, o) }
  init { u8:0 }
  next(cnt: u8) {
    let (tok, x) = recv(join(), i);
    send(tok, o, x + cnt);
    cnt + u8:1
  }
}
