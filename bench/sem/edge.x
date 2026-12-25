// Edge cases for the differential test of the semantics: operations that are rare or absent in the corpus,
// and boundary behaviour (division by zero, shift amounts not smaller than the width, out-of-range array
// reads and writes, signed arithmetic). Every result is sent out, so the comparison sees all of them.
fn dbl(x: u8) -> u8 { x + x }

proc Edge {
  xs: chan<u8> in;
  ys: chan<u8> in;
  o1: chan<(u8, u8, s8, s8, s16, u16)> out;
  o2: chan<(u8, u8, s8, u8, u8, u8)> out;
  o3: chan<(u8[4], u8, u8[3], u8[8], u8[4], u1, u4)> out;
  config(xs: chan<u8> in, ys: chan<u8> in, o1: chan<(u8, u8, s8, s8, s16, u16)> out,
         o2: chan<(u8, u8, s8, u8, u8, u8)> out, o3: chan<(u8[4], u8, u8[3], u8[8], u8[4], u1, u4)> out) {
    (xs, ys, o1, o2, o3)
  }
  init { u8[4]:[1, 2, 3, 4] }
  next(mem: u8[4]) {
    let (t0, x) = recv(join(), xs);
    let (t1, y) = recv(t0, ys);
    let sx = x as s8;
    let sy = y as s8;
    let t2 = send(t1, o1, (x / y, x % y, sx / sy, sx % sy, (sx as s16) * (sy as s16), (x as u16) * (y as u16)));
    let t3 = send(t2, o2, (x << y, x >> y, sx >> y, x[y +: u4] as u8, xor_reduce(x) as u8, bit_slice_update(x, y, u2:3)));
    let upd = update(mem, y, x);
    let rd = mem[y];
    let sl = array_slice(mem, y, u8[3]:[0, ...]);
    let cat = mem ++ upd;
    let mp = map(mem, dbl);
    send(t3, o3, (upd, rd, sl, cat, mp, or_reduce(x) ^ and_reduce(y), encode(decode<u16>(y as u4))));
    upd
  }
}
