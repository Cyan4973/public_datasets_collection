#!/usr/bin/env python3
"""KataGo self-play tdata .npz -> int8 spatial value-target series (build side).

Subcommands
  check-member  validate one fetched tar slice (512-byte ustar header + npz data)
                and write the bare npz (used by download.sh)
  selftest      decode a synthetic npz with known content
  build         emit samples + index from the pinned, downloaded npz files

Decoding (pure stdlib): zipfile opens the npz, member 'valueTargetsNCHW' (no
.npy suffix, deflate) is an npy v1/v2 array, descr '|i1', C order, shape
(N,5,19,19). For row r and channel c the 361-point map is
body[r*1805 + c*361 : r*1805 + (c+1)*361]. Channel 4 (final area/territory,
[-120,120]) and channel 2 (board 8 turns later, {-1,0,1}) are emitted as raw
int8, rows in stored order.

On-board mask: member 'binaryInputNCHWPacked' (npy '|u1', C order, shape
(N,22,46), N equal to valueTargetsNCHW's N). Channel 0 of each row is the
on-board plane, packed MSB-first (np.packbits order): the first 361 bits are
the 19x19 data plane, row-major. Each row's on-board set must be exactly a
top-left-anchored w x h rectangle with 7 <= w,h <= 19 (KataGo games on boards
smaller than 19x19 occupy the top-left w x h cells of the fixed 19x19 plane),
and every off-board cell must be 0 in both emitted channels.
"""
import argparse
import ast
import hashlib
import io
import json
import os
import sys
import zipfile

DATASET_ID = "modelscope_zhizigo_katago_selfplay_territory_ownership_targets_i8"
MEMBER = "valueTargetsNCHW"
NCH, H, W = 5, 19, 19
AREA = H * W
ROW = NCH * AREA
SERIES = [
    # series_id, channel, allowed value set (None = range check), lo, hi
    ("katago_final_area_territory_target_i8", 4, None, -120, 120),
    ("katago_future_board_stones_plus8_i8", 2, {-1, 0, 1}, -1, 1),
]
MAX_ZERO_FRACTION = 0.80
MASK_MEMBER = "binaryInputNCHWPacked"
MASK_C, MASK_B = 22, 46
MIN_SIDE, MAX_SIDE = 7, 19


def _pack_rect(w, h):
    out = bytearray(MASK_B)
    for y in range(h):
        for x in range(w):
            i = y * W + x
            out[i >> 3] |= 0x80 >> (i & 7)
    return bytes(out)


# packed channel-0 bytes of every legal top-left w x h on-board rectangle -> (w, h)
RECTS = {_pack_rect(w, h): (w, h)
         for w in range(MIN_SIDE, MAX_SIDE + 1) for h in range(MIN_SIDE, MAX_SIDE + 1)}


def load_members(path):
    rows = []
    with open(path) as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            t, tsize, tsha, member, hoff, doff, size, sha, nrows = line.rstrip("\n").split("\t")
            rows.append(dict(tar=t, tar_size=int(tsize), tar_sha256=tsha, member=member,
                             header_offset=int(hoff), data_offset=int(doff), size=int(size),
                             sha256=sha, rows=int(nrows)))
    return rows


def local_npz_path(download_dir, m):
    tarstem = m["tar"][:-4]
    return os.path.join(download_dir, tarstem, os.path.basename(m["member"]))


def parse_npy(raw, descr="|i1", tail=(NCH, H, W)):
    if raw[:6] != b"\x93NUMPY":
        raise ValueError("not an npy payload")
    major = raw[6]
    if major == 1:
        hl = int.from_bytes(raw[8:10], "little")
        start = 10
    elif major in (2, 3):
        hl = int.from_bytes(raw[8:12], "little")
        start = 12
    else:
        raise ValueError(f"unsupported npy version {major}")
    hdr = ast.literal_eval(raw[start:start + hl].decode("latin1"))
    body = raw[start + hl:]
    if hdr.get("descr") != descr:
        raise ValueError(f"descr {hdr.get('descr')!r} != {descr!r}")
    if hdr.get("fortran_order"):
        raise ValueError("fortran_order True")
    shape = tuple(hdr["shape"])
    if len(shape) != 1 + len(tail) or shape[1:] != tuple(tail):
        raise ValueError(f"shape {shape} != (N,{','.join(map(str, tail))})")
    n = shape[0]
    rowlen = 1
    for d in tail:
        rowlen *= d
    if n < 1 or len(body) != n * rowlen:
        raise ValueError(f"body length {len(body)} != {n}*{rowlen}")
    return n, body


def read_value_targets(npz_bytes):
    with zipfile.ZipFile(io.BytesIO(npz_bytes)) as z:
        names = z.namelist()
        if MEMBER not in names:
            raise ValueError(f"{MEMBER} missing; members={names}")
        return parse_npy(z.read(MEMBER))


def read_npz(npz_bytes):
    """-> (n, valueTargetsNCHW body, per-row board dims [(w, h), ...])"""
    with zipfile.ZipFile(io.BytesIO(npz_bytes)) as z:
        names = z.namelist()
        for nm in (MEMBER, MASK_MEMBER):
            if nm not in names:
                raise ValueError(f"{nm} missing; members={names}")
        n, body = parse_npy(z.read(MEMBER))
        nm_, mbody = parse_npy(z.read(MASK_MEMBER), "|u1", (MASK_C, MASK_B))
    if nm_ != n:
        raise ValueError(f"{MASK_MEMBER} rows {nm_} != {MEMBER} rows {n}")
    return n, body, board_dims(n, mbody)


def board_dims(n, mbody):
    stride = MASK_C * MASK_B
    dims = []
    for r in range(n):
        wh = RECTS.get(bytes(mbody[r * stride:r * stride + MASK_B]))
        if wh is None:
            raise ValueError(f"row {r}: on-board plane is not a top-left w x h rectangle "
                             f"with {MIN_SIDE}<=w,h<={MAX_SIDE}")
        dims.append(wh)
    return dims


def check_offboard(sid, buf, dims):
    """Fail if any off-board cell is non-zero; return the number of off-board cells."""
    off = 0
    for r, (w, h) in enumerate(dims):
        if w == W and h == H:
            continue
        base = r * AREA
        for y in range(h):
            if any(buf[base + y * W + w:base + (y + 1) * W]):
                raise ValueError(f"{sid}: row {r} ({w}x{h} board) has non-zero off-board cells")
        if any(buf[base + h * W:base + AREA]):
            raise ValueError(f"{sid}: row {r} ({w}x{h} board) has non-zero off-board cells")
        off += AREA - w * h
    return off


def board_mix(dims):
    full = sum(1 for w, h in dims if w == W and h == H)
    square = sum(1 for w, h in dims if w == h and w < W)
    rect = sum(1 for w, h in dims if w != h)
    return dict(rows_19x19=full, rows_smaller_square=square, rows_rectangular=rect)


def extract_channel(n, body, ch):
    out = bytearray(n * AREA)
    mv = memoryview(body)
    for r in range(n):
        s = r * ROW + ch * AREA
        out[r * AREA:(r + 1) * AREA] = mv[s:s + AREA]
    return bytes(out)


def stats(buf):
    hist = [0] * 256
    for b in buf:  # bytes iterate as ints
        hist[b] += 1
    vals = [(i - 256 if i > 127 else i) for i in range(256) if hist[i]]
    zero_rows = 0
    n = len(buf) // AREA
    zrow = bytes(AREA)
    for r in range(n):
        if buf[r * AREA:(r + 1) * AREA] == zrow:
            zero_rows += 1
    return dict(min=min(vals), max=max(vals), distinct=len(vals),
                zero_fraction=hist[0] / len(buf), zero_rows=zero_rows, values=set(vals))


def check_series_stats(sid, st, allowed, lo, hi):
    if st["min"] < lo or st["max"] > hi:
        raise ValueError(f"{sid}: values outside [{lo},{hi}]: {st['min']}..{st['max']}")
    if allowed is not None and not st["values"] <= allowed:
        raise ValueError(f"{sid}: values {sorted(st['values'] - allowed)} outside {sorted(allowed)}")
    if st["distinct"] < 3:
        raise ValueError(f"{sid}: degenerate ({st['distinct']} distinct values)")
    if st["zero_fraction"] >= MAX_ZERO_FRACTION:
        raise ValueError(f"{sid}: zero fraction {st['zero_fraction']:.3f} >= {MAX_ZERO_FRACTION}")


# ---------------------------------------------------------------- check-member
def cmd_check_member(a):
    raw = open(a.slice, "rb").read()
    if len(raw) != 512 + a.size:
        raise SystemExit(f"slice length {len(raw)} != 512+{a.size}")
    h = raw[:512]
    if h[257:262] != b"ustar":
        raise SystemExit("tar header magic is not ustar")
    chk = sum(h[:148]) + 8 * 32 + sum(h[156:])
    stored = int(h[148:156].rstrip(b"\0 ").decode() or "0", 8)
    if chk != stored:
        raise SystemExit(f"tar header checksum {chk} != stored {stored}")
    name = h[0:100].rstrip(b"\0").decode()
    prefix = h[345:500].rstrip(b"\0").decode() if h[257:263] == b"ustar\x00" else ""
    full = f"{prefix}/{name}" if prefix else name
    if full != a.member:
        raise SystemExit(f"tar header name {full!r} != pinned {a.member!r}")
    typ = h[156:157]
    if typ not in (b"0", b"\0"):
        raise SystemExit(f"tar header type {typ!r} is not a regular file")
    size = int(h[124:136].rstrip(b"\0 ").decode(), 8)
    if size != a.size:
        raise SystemExit(f"tar header size {size} != pinned {a.size}")
    data = raw[512:]
    sha = hashlib.sha256(data).hexdigest()
    if sha != a.sha256:
        raise SystemExit(f"npz sha256 {sha} != pinned {a.sha256}")
    n, body, dims = read_npz(data)
    if n != a.rows:
        raise SystemExit(f"valueTargetsNCHW rows {n} != pinned {a.rows}")
    for sid, ch, allowed, lo, hi in SERIES:
        buf = extract_channel(n, body, ch)
        check_series_stats(sid, stats(buf), allowed, lo, hi)
        check_offboard(sid, buf, dims)
    tmp = a.out + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, a.out)
    print(f"ok member={os.path.basename(a.member)} rows={n} sha256={sha[:16]}")


# ---------------------------------------------------------------- selftest
def make_npy(n, payload):
    hdr = "{'descr': '|i1', 'fortran_order': False, 'shape': (%d, 5, 19, 19), }" % n
    pad = 64 - (10 + len(hdr) + 1) % 64
    hdr = hdr + " " * pad + "\n"
    return b"\x93NUMPY\x01\x00" + len(hdr).to_bytes(2, "little") + hdr.encode() + payload


def cmd_selftest(_a):
    import random
    rnd = random.Random(7)
    n = 7
    body = bytearray(n * ROW)
    for i in range(len(body)):
        body[i] = rnd.randrange(256)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("globalTargetsNC", b"x" * 100)
        z.writestr(MEMBER, make_npy(n, bytes(body)))
    n2, b2 = read_value_targets(buf.getvalue())
    assert n2 == n and b2 == bytes(body)
    for ch in range(NCH):
        got = extract_channel(n, b2, ch)
        exp = b"".join(bytes(body[r * ROW + ch * AREA: r * ROW + (ch + 1) * AREA]) for r in range(n))
        assert got == exp, ch
        # point (r, y, x) check against the C-order index formula
        r, y, x = 5, 11, 3
        assert got[r * AREA + y * W + x] == body[((r * NCH + ch) * H + y) * W + x]
    for bad in (make_npy(n, bytes(body)).replace(b"|i1", b"<i2"),
                make_npy(n, bytes(body[:-1]))):
        try:
            parse_npy(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("bad npy accepted")

    # on-board mask: rows of known (w, h), packed with an independent bit-string packer
    def pack_bits(bitstr):
        bitstr = bitstr + "0" * (MASK_B * 8 - len(bitstr))
        return bytes(int(bitstr[i:i + 8], 2) for i in range(0, len(bitstr), 8))

    want = [(19, 19), (9, 9), (13, 11), (7, 19), (19, 7), (18, 18), (7, 7)]
    n = len(want)
    mbody = bytearray(rnd.randrange(256) for _ in range(n * MASK_C * MASK_B))
    tbody = bytearray(n * ROW)
    for r, (w, h) in enumerate(want):
        bits = "".join("1" if (y < h and x < w) else "0" for y in range(H) for x in range(W))
        mbody[r * MASK_C * MASK_B:r * MASK_C * MASK_B + MASK_B] = pack_bits(bits)
        for ch in range(NCH):
            for i, b in enumerate(bits):
                if b == "1":
                    tbody[r * ROW + ch * AREA + i] = rnd.choice((1, 255, 120, 136))
    mhdr = "{'descr': '|u1', 'fortran_order': False, 'shape': (%d, 22, 46), }" % n
    mhdr = mhdr + " " * (64 - (10 + len(mhdr) + 1) % 64) + "\n"
    mnpy = b"\x93NUMPY\x01\x00" + len(mhdr).to_bytes(2, "little") + mhdr.encode() + bytes(mbody)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MASK_MEMBER, mnpy)
        z.writestr(MEMBER, make_npy(n, bytes(tbody)))
    n2, b2, dims = read_npz(buf.getvalue())
    assert n2 == n and dims == want, dims
    exp_off = sum(AREA - w * h for w, h in want)
    for ch in (2, 4):
        assert check_offboard("t", extract_channel(n, b2, ch), dims) == exp_off
    assert board_mix(dims) == dict(rows_19x19=1, rows_smaller_square=3, rows_rectangular=3)
    bad_t = bytearray(extract_channel(n, b2, 4))
    bad_t[1 * AREA + 3 * W + 9] = 1  # (y=3, x=9) is off-board on the 9x9 row
    try:
        check_offboard("t", bytes(bad_t), dims)
    except ValueError:
        pass
    else:
        raise AssertionError("non-zero off-board cell accepted")
    for bits in ("0" + "1" * 9 + "0" * 9 + ("0" + "1" * 9 + "0" * 9) * 8,  # not anchored at x=0
                 ("1" * 6 + "0" * 13) * 6,  # 6x6 below the minimum side
                 ("1" * 9 + "0" * 10) * 8 + "1" * 8):  # ragged last row
        try:
            board_dims(1, pack_bits(bits) + bytes(MASK_B * (MASK_C - 1)))
        except ValueError:
            pass
        else:
            raise AssertionError("bad on-board plane accepted")
    print("selftest ok")


# ---------------------------------------------------------------- build
def cmd_build(a):
    members = load_members(a.members)
    rows_out = []
    totals = {sid: [0, 0, 0] for sid, *_ in SERIES}
    mix_tot = {}
    for m in members:
        p = local_npz_path(a.download_dir, m)
        data = open(p, "rb").read()
        if len(data) != m["size"] or hashlib.sha256(data).hexdigest() != m["sha256"]:
            raise SystemExit(f"FATAL: {p} size/sha256 mismatch (re-run download.sh)")
        n, body, dims = read_npz(data)
        if n != m["rows"]:
            raise SystemExit(f"FATAL: {p} rows {n} != pinned {m['rows']}")
        mix = board_mix(dims)
        tarstem = m["tar"][:-4]
        stem = os.path.basename(m["member"])[:-4]
        for sid, ch, allowed, lo, hi in SERIES:
            buf = extract_channel(n, body, ch)
            st = stats(buf)
            check_series_stats(sid, st, allowed, lo, hi)
            offboard = check_offboard(sid, buf, dims)
            rel = f"samples/{DATASET_ID}/{sid}/{tarstem}/{stem}.i8"
            out = os.path.join(a.data_root, rel)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out + ".tmp", "wb") as fh:
                fh.write(buf)
            os.replace(out + ".tmp", out)
            rows_out.append(dict(
                dataset_id=DATASET_ID, series_id=sid, sample_path=rel,
                numeric_kind="int", bit_width=8, endianness="little",
                element_size_bytes=1, sample_size_bytes=len(buf), value_count=len(buf),
                rows=n, board_points=AREA, source_channel=ch,
                source_tar=m["tar"], source_member=m["member"], source_sha256=m["sha256"],
                min=st["min"], max=st["max"], distinct_values=st["distinct"],
                zero_fraction=round(st["zero_fraction"], 6), all_zero_rows=st["zero_rows"],
                offboard_value_count=offboard, **mix,
                sha256=hashlib.sha256(buf).hexdigest()))
            totals[sid][0] += 1
            totals[sid][1] += len(buf)
            totals[sid][2] += offboard
        mix_tot = {k: mix_tot.get(k, 0) + v for k, v in mix.items()}
        print(f"built {tarstem}/{stem} rows={n} " + " ".join(f"{k}={v}" for k, v in mix.items()))
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    with open(a.index + ".tmp", "w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    for sid, (c, b, o) in totals.items():
        print(f"series={sid} samples={c} bytes={b} offboard_values={o} ({o / b:.4%})")
    print("board_mix " + " ".join(f"{k}={v}" for k, v in mix_tot.items()))


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("check-member")
    p.add_argument("--slice", required=True)
    p.add_argument("--member", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--rows", type=int, required=True)
    p.add_argument("--out", required=True)
    sp.add_parser("selftest")
    p = sp.add_parser("build")
    p.add_argument("--members", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--index", required=True)
    a = ap.parse_args()
    {"check-member": cmd_check_member, "selftest": cmd_selftest, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    try:
        main()
    except ValueError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(1)
