// Reference: number of outstanding requests (issue +1, retire -1), reported every activation.
proc Top {
  issue: chan<bool> in;
  retire: chan<bool> in;
  o: chan<u16> out;
  config(issue: chan<bool> in, retire: chan<bool> in, o: chan<u16> out) { (issue, retire, o) }
  init { u16:0 }
  next(outstanding: u16) {
    let (t0, i) = recv(join(), issue);
    let (t1, r) = recv(t0, retire);
    let n = outstanding + (if i { u16:1 } else { u16:0 }) - (if r { u16:1 } else { u16:0 });
    send(t1, o, n);
    n
  }
}
