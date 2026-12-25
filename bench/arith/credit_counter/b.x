// Re-encoded: two monotone counters; the outstanding count is their difference.
proc Top {
  issue: chan<bool> in;
  retire: chan<bool> in;
  o: chan<u16> out;
  config(issue: chan<bool> in, retire: chan<bool> in, o: chan<u16> out) { (issue, retire, o) }
  init { (u16:0, u16:0) }
  next(st: (u16, u16)) {
    let (issued, retired) = st;
    let (t0, i) = recv(join(), issue);
    let (t1, r) = recv(t0, retire);
    let issued2 = issued + (if i { u16:1 } else { u16:0 });
    let retired2 = retired + (if r { u16:1 } else { u16:0 });
    send(t1, o, issued2 - retired2);
    (issued2, retired2)
  }
}
