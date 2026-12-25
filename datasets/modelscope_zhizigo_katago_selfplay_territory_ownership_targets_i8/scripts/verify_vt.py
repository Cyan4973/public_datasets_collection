#!/usr/bin/env python3
"""Independent re-derivation of the KataGo value-target samples (verify side).

Does not use zipfile or ast: walks the zip central directory by hand, inflates
the 'valueTargetsNCHW' entry with raw zlib, parses the npy header with a
strict regex, gathers each channel with a per-point C-order index, and
byte-compares against the emitted samples. Also checks index fields, manifest
sample_count / total_size_bytes, value domains, the zero-fraction ceiling,
duplicate payloads, and the repository floors.

On-board mask (independent path): 'binaryInputNCHWPacked' npy '|u1' (N,22,46);
channel 0's 46 bytes are read as one big-endian integer, the 7 pad bits must
be 0, and the remaining 361-bit plane must equal the integer of a top-left
w x h rectangle (w = set bits in board row 0, h = number of non-empty board
rows, 7 <= w,h <= 19). Every off-board cell of both emitted channels must be
0, and the per-sample board-size counts and off-board value counts must match
the index and the expected totals below.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import zlib

DATASET_ID = "modelscope_zhizigo_katago_selfplay_territory_ownership_targets_i8"
SPEC = {
    "katago_final_area_territory_target_i8": (4, None, -120, 120),
    "katago_future_board_stones_plus8_i8": (2, {-1, 0, 1}, -1, 1),
}
MAX_ZERO_FRACTION = 0.80
MASK_RE = re.compile(
    r"^\{'descr': ?'\|u1', ?'fortran_order': ?False, ?'shape': ?\((\d+), ?22, ?46\),? ?\} *\n$")
# measured over the 56 pinned npz files (judge-confirmed, 2026-12-25)
EXPECTED_MIX = {"rows_19x19": 165991, "rows_smaller_square": 62030, "rows_rectangular": 12414}
EXPECTED_ROWS = 240435
EXPECTED_OFFBOARD_PER_SERIES = 7718711


def rect_int(w, h):
    v = 0
    for y in range(h):
        for x in range(w):
            v |= 1 << (360 - (y * 19 + x))
    return v


RECT_INT = {}
OFF_IDX = {}
for _w in range(7, 20):
    for _h in range(7, 20):
        RECT_INT[(_w, _h)] = rect_int(_w, _h)
        OFF_IDX[(_w, _h)] = [i for i in range(361) if not (i // 19 < _h and i % 19 < _w)]
NPY_RE = re.compile(
    r"^\{'descr': ?'\|i1', ?'fortran_order': ?False, ?'shape': ?\((\d+), ?5, ?19, ?19\),? ?\} *\n$")


def fail(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def zip_entry(data, wanted):
    eocd = data.rfind(b"PK\x05\x06")
    if eocd < 0:
        fail("no zip end-of-central-directory")
    n_entries, cd_size, cd_off = struct.unpack_from("<HII", data, eocd + 10)
    p = cd_off
    for _ in range(n_entries):
        if data[p:p + 4] != b"PK\x01\x02":
            fail("bad central directory entry")
        method, = struct.unpack_from("<H", data, p + 10)
        csize, usize, nlen, xlen, clen = struct.unpack_from("<IIHHH", data, p + 20)
        loff, = struct.unpack_from("<I", data, p + 42)
        name = data[p + 46:p + 46 + nlen].decode()
        extra = data[p + 46 + nlen:p + 46 + nlen + xlen]
        if name == wanted:
            if 0xFFFFFFFF in (csize, usize, loff):  # zip64 extra field
                q = 0
                vals = []
                while q + 4 <= len(extra):
                    hid, hl = struct.unpack_from("<HH", extra, q)
                    if hid == 1:
                        vals = list(struct.unpack_from("<%dQ" % (hl // 8), extra, q + 4))
                    q += 4 + hl
                if usize == 0xFFFFFFFF:
                    usize = vals.pop(0)
                if csize == 0xFFFFFFFF:
                    csize = vals.pop(0)
                if loff == 0xFFFFFFFF:
                    loff = vals.pop(0)
            if data[loff:loff + 4] != b"PK\x03\x04":
                fail("bad local header")
            ln, lx = struct.unpack_from("<HH", data, loff + 26)
            start = loff + 30 + ln + lx
            comp = data[start:start + csize]
            if method == 8:
                raw = zlib.decompressobj(-15).decompress(comp)
            elif method == 0:
                raw = comp
            else:
                fail(f"unsupported zip method {method}")
            if len(raw) != usize:
                fail(f"{wanted}: inflated {len(raw)} != {usize}")
            return raw
        p += 46 + nlen + xlen + clen
    fail(f"{wanted} not in zip")


def decode_mask(npz, n):
    raw = zip_entry(npz, "binaryInputNCHWPacked")
    if raw[:8] != b"\x93NUMPY\x01\x00":
        fail("binaryInputNCHWPacked is not npy v1.0")
    hl, = struct.unpack_from("<H", raw, 8)
    m = MASK_RE.match(raw[10:10 + hl].decode("latin1"))
    if not m:
        fail(f"unexpected mask npy header {raw[10:10 + hl]!r}")
    if int(m.group(1)) != n:
        fail(f"mask rows {m.group(1)} != valueTargetsNCHW rows {n}")
    body = raw[10 + hl:]
    if len(body) != n * 22 * 46:
        fail("mask npy body length mismatch")
    dims = []
    for r in range(n):
        v = int.from_bytes(body[r * 1012:r * 1012 + 46], "big")
        if v & 0x7F:
            fail(f"mask row {r}: non-zero pad bits")
        plane = v >> 7
        w = bin((plane >> (361 - 19)) & 0x7FFFF).count("1")
        h = sum(1 for y in range(19) if (plane >> (361 - 19 * (y + 1))) & 0x7FFFF)
        if not (7 <= w <= 19 and 7 <= h <= 19) or plane != RECT_INT[(w, h)]:
            fail(f"mask row {r}: on-board plane is not a top-left w x h rectangle, 7<=w,h<=19")
        dims.append((w, h))
    return dims


def offboard_count(rel, got, dims):
    total = 0
    for r, wh in enumerate(dims):
        idx = OFF_IDX[wh]
        if not idx:
            continue
        base = r * 361
        for i in idx:
            if got[base + i]:
                fail(f"{rel}: row {r} ({wh[0]}x{wh[1]}) off-board cell {i} is non-zero")
        total += len(idx)
    return total


def decode(npz):
    raw = zip_entry(npz, "valueTargetsNCHW")
    if raw[:8] != b"\x93NUMPY\x01\x00":
        fail("valueTargetsNCHW is not npy v1.0")
    hl, = struct.unpack_from("<H", raw, 8)
    m = NPY_RE.match(raw[10:10 + hl].decode("latin1"))
    if not m:
        fail(f"unexpected npy header {raw[10:10 + hl]!r}")
    n = int(m.group(1))
    body = raw[10 + hl:]
    if len(body) != n * 5 * 19 * 19:
        fail("npy body length mismatch")
    return n, body


def gather(n, body, ch):
    out = bytearray(n * 361)
    i = 0
    for r in range(n):
        for y in range(19):
            base = ((r * 5 + ch) * 19 + y) * 19
            out[i:i + 19] = body[base:base + 19]
            i += 19
    return bytes(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--members", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    a = ap.parse_args()

    man = tomllib.load(open(a.manifest, "rb"))
    mser = {s["id"]: s for s in man["series"]}
    if set(mser) != set(SPEC):
        fail(f"manifest series {sorted(mser)} != {sorted(SPEC)}")
    for sid, s in mser.items():
        if s.get("role") != "primary" or s.get("numeric_kind") != "int" or s.get("bit_width") != 8:
            fail(f"{sid}: manifest role/kind/width wrong")

    members = []
    for line in open(a.members):
        if line.strip() and not line.startswith("#"):
            f = line.rstrip("\n").split("\t")
            members.append(dict(tar=f[0], member=f[3], size=int(f[6]), sha256=f[7], rows=int(f[8])))

    idx = [json.loads(l) for l in open(a.index) if l.strip()]
    by_path = {}
    for r in idx:
        for k in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count"):
            if k not in r:
                fail(f"index row missing {k}")
        if r["dataset_id"] != DATASET_ID or r["numeric_kind"] != "int" or r["bit_width"] != 8 \
                or r["endianness"] != "little" or r["element_size_bytes"] != 1:
            fail(f"index row fields wrong: {r['sample_path']}")
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r
    if len(idx) != len(members) * len(SPEC):
        fail(f"index has {len(idx)} rows, expected {len(members) * len(SPEC)}")

    totals = {sid: [0, 0, 0] for sid in SPEC}
    mix_tot = {k: 0 for k in EXPECTED_MIX}
    rows_tot = 0
    seen_hash = {}
    sizes = {sid: [] for sid in SPEC}
    for m in members:
        p = os.path.join(a.download_dir, m["tar"][:-4], os.path.basename(m["member"]))
        npz = open(p, "rb").read()
        if len(npz) != m["size"] or hashlib.sha256(npz).hexdigest() != m["sha256"]:
            fail(f"{p}: size/sha256 mismatch")
        n, body = decode(npz)
        if n != m["rows"]:
            fail(f"{p}: rows {n} != {m['rows']}")
        dims = decode_mask(npz, n)
        mix = {"rows_19x19": sum(1 for w, h in dims if w == h == 19),
               "rows_smaller_square": sum(1 for w, h in dims if w == h and w != 19),
               "rows_rectangular": sum(1 for w, h in dims if w != h)}
        if sum(mix.values()) != n:
            fail(f"{p}: board mix does not cover all rows")
        for k in mix:
            mix_tot[k] += mix[k]
        rows_tot += n
        stem = os.path.basename(m["member"])[:-4]
        for sid, (ch, allowed, lo, hi) in SPEC.items():
            rel = f"samples/{DATASET_ID}/{sid}/{m['tar'][:-4]}/{stem}.i8"
            r = by_path.get(rel)
            if r is None:
                fail(f"missing index row {rel}")
            exp = gather(n, body, ch)
            got = open(os.path.join(a.data_root, rel), "rb").read()
            if got != exp:
                fail(f"{rel}: bytes differ from independent re-derivation")
            if r["sample_size_bytes"] != len(got) or r["value_count"] != len(got) or len(got) != n * 361:
                fail(f"{rel}: index size fields wrong")
            vals = [b - 256 if b > 127 else b for b in set(got)]
            if min(vals) < lo or max(vals) > hi:
                fail(f"{rel}: values outside [{lo},{hi}]")
            if allowed is not None and not set(vals) <= allowed:
                fail(f"{rel}: values outside {sorted(allowed)}")
            if len(vals) < 3:
                fail(f"{rel}: degenerate, {len(vals)} distinct values")
            if r.get("min") != min(vals) or r.get("max") != max(vals):
                fail(f"{rel}: index min/max mismatch")
            off = offboard_count(rel, got, dims)
            if r.get("offboard_value_count") != off:
                fail(f"{rel}: index offboard_value_count {r.get('offboard_value_count')} != {off}")
            for k, v in mix.items():
                if r.get(k) != v:
                    fail(f"{rel}: index {k} {r.get(k)} != {v}")
            totals[sid][2] += off
            zf = got.count(0) / len(got)
            if zf >= MAX_ZERO_FRACTION:
                fail(f"{rel}: zero fraction {zf:.3f} >= {MAX_ZERO_FRACTION}")
            h = hashlib.sha256(got).hexdigest()
            if h in seen_hash:
                fail(f"{rel}: duplicate payload of {seen_hash[h]}")
            seen_hash[h] = rel
            totals[sid][0] += 1
            totals[sid][1] += len(got)
            sizes[sid].append(len(got))

    grand_vals = 0
    if mix_tot != EXPECTED_MIX or rows_tot != EXPECTED_ROWS:
        fail(f"board mix {mix_tot} rows {rows_tot} != expected {EXPECTED_MIX} rows {EXPECTED_ROWS}")
    print(f"board_mix rows={rows_tot} " + " ".join(f"{k}={v} ({v / rows_tot:.2%})" for k, v in mix_tot.items()))
    for sid, (c, b, o) in totals.items():
        if o != EXPECTED_OFFBOARD_PER_SERIES:
            fail(f"{sid}: off-board values {o} != expected {EXPECTED_OFFBOARD_PER_SERIES}")
        print(f"series={sid} offboard_values={o} ({o / b:.4%}), all zero")
    for sid, (c, b, _o) in totals.items():
        s = mser[sid]
        if s["sample_count"] != c or s["total_size_bytes"] != b:
            fail(f"{sid}: manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                 f"!= realized {c}/{b}")
        med = sorted(sizes[sid])[len(sizes[sid]) // 2]
        if med < 1000:
            fail(f"{sid}: median sample {med} values < 1000")
        grand_vals += b
        print(f"series={sid} samples={c} bytes={b} median_values={med}")
    if grand_vals < 10000:
        fail("below aggregate floor")
    if grand_vals > 1_000_000_000:
        fail("above 1 GB cap")
    print(f"verify ok: {len(idx)} samples, {grand_vals} primary bytes")


if __name__ == "__main__":
    main()
