"""Independent verifier for the UOEMD motor-temperature samples.

Re-derives every sample from the downloaded MAT files with its own MAT v5
walker (not scripts/uoemd.py), byte-compares the outputs, recomputes index
statistics from the stored float64, fits the ADC lattice from scratch over all
files, and checks non-degeneracy, the full 8 x 8 x 2 grid and manifest totals.

Usage
  verify_samples.py --selftest
  verify_samples.py <members.tsv> <mat_dir> <index.jsonl> <manifest.toml>
                    <data_root> <dataset_id> <series_id>
"""
import array
import collections
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zlib

ROWS, COLS, TCOL = 420_000, 5, 4  # TCOL: 0-based column index of temperature
EXPECT_FILES = 128
REF_STEP = 0.032884721
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format")


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def elements(buf, start):
    """Yield (type, payload_memoryview) of consecutive MAT data elements."""
    mv = memoryview(buf)
    pos = start
    while pos < len(buf):
        word0 = int.from_bytes(mv[pos:pos + 4], "little")
        if word0 & 0xFFFF0000:
            size = word0 >> 16
            yield word0 & 0xFFFF, mv[pos + 4:pos + 4 + size]
            pos += 8
            continue
        size = int.from_bytes(mv[pos + 4:pos + 8], "little")
        if pos + 8 + size > len(buf):
            raise ValueError("element overruns buffer")
        yield word0, mv[pos + 8:pos + 8 + size]
        pos += 8 + size
        if word0 != 15:  # compressed elements are not padded
            pos += (-size) % 8


def temperature_column(mat_bytes):
    if mat_bytes[:10] != b"MATLAB 5.0" or mat_bytes[126:128] != b"IM":
        raise ValueError("bad MAT header")
    found = []
    for typ, payload in elements(mat_bytes, 128):
        if typ == 15:
            inner = zlib.decompress(bytes(payload))
            typ2, payload = next(elements(inner, 0))
            if typ2 != 14:
                raise ValueError("compressed element is not a matrix")
        elif typ != 14:
            raise ValueError(f"top-level type {typ}")
        subs = list(elements(bytes(payload), 0))
        flags = int.from_bytes(subs[0][1][:4], "little")
        dims = list(struct.unpack(f"<{len(subs[1][1]) // 4}i", subs[1][1]))
        name = bytes(subs[2][1]).decode("latin-1")
        found.append((name, flags, dims, subs[3:]))
    hits = [f for f in found if f[0] == "data"]
    if len(hits) != 1:
        raise ValueError(f"'data' found {len(hits)} times among {[f[0] for f in found]}")
    _n, flags, dims, rest = hits[0]
    if flags & 0xFF != 6 or flags & 0x800 or dims != [ROWS, COLS] or len(rest) != 1:
        raise ValueError(f"'data' class {flags & 0xFF} dims {dims} parts {len(rest)}")
    typ, real = rest[0]
    if typ != 9 or len(real) != ROWS * COLS * 8:
        raise ValueError(f"real part type {typ} len {len(real)}")
    return bytes(real[TCOL * ROWS * 8:(TCOL + 1) * ROWS * 8])


def selftest():
    n_rows = 64
    vals = [float(i) for i in range(n_rows * COLS)]
    real = struct.pack(f"<{len(vals)}d", *vals)
    def el(t, b):
        return struct.pack("<II", t, len(b)) + b + b"\0" * ((-len(b)) % 8)
    body = (el(6, struct.pack("<II", 6, 0)) + el(5, struct.pack("<ii", n_rows, COLS))
            + struct.pack("<HH", 1, 4) + b"data" + el(9, real))
    mat = (b"MATLAB 5.0 MAT-file selftest".ljust(124, b" ") + b"\x00\x01IM"
           + el(14, el(6, struct.pack("<II", 6, 0)) + el(5, struct.pack("<ii", 1, 1))
                + struct.pack("<HH", 1, 1) + b"z\0\0\0" + el(9, struct.pack("<d", 9.0))))
    z = zlib.compress(struct.pack("<II", 14, len(body)) + body)
    mat += struct.pack("<II", 15, len(z)) + z
    global ROWS
    saved, ROWS = ROWS, n_rows
    try:
        got = temperature_column(mat)
        assert got == struct.pack(f"<{n_rows}d", *vals[TCOL * n_rows:(TCOL + 1) * n_rows]), "column slice"
        try:
            temperature_column(mat[:-40])
            raise AssertionError("truncated MAT accepted")
        except (ValueError, zlib.error):
            pass
    finally:
        ROWS = saved
    print("verify selftest ok: independent MAT walker (uncompressed + miCOMPRESSED, small name tags)")


def fit_lattice(values):
    """Least-squares affine lattice fit over the distinct values."""
    vs = sorted(values)
    diffs = [b - a for a, b in zip(vs, vs[1:])]
    step = min(d for d in diffs if d > 1e-4)
    for _ in range(4):
        ks = [round((v - vs[0]) / step) for v in vs]
        mk, mv = sum(ks) / len(ks), sum(vs) / len(vs)
        sxx = sum((k - mk) ** 2 for k in ks)
        step = sum((k - mk) * (v - mv) for k, v in zip(ks, vs)) / sxx
        off = mv - step * mk
    resid = max(abs((v - off) / step - round((v - off) / step)) for v in vs)
    return step, off, resid


def main(members_tsv, mat_dir, index_path, manifest_path, data_root, dataset_id, series_id):
    lines = [ln.rstrip("\n").split("\t") for ln in open(members_tsv, encoding="utf-8")
             if ln.strip() and not ln.startswith("#")]
    members = {r[0]: dict(zip(lines[0], r)) for r in lines[1:]}
    if len(members) != EXPECT_FILES:
        fail(f"{len(members)} pinned members")
    rows = [json.loads(ln) for ln in open(index_path, encoding="utf-8") if ln.strip()]
    if len(rows) != EXPECT_FILES:
        fail(f"index has {len(rows)} rows, expected {EXPECT_FILES}")
    grid, hashes, pooled = set(), {}, set()
    total_bytes = total_values = 0
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["float_format"]) != (dataset_id, series_id, "float", 64, "little", 8, "ieee754"):
            fail(f"bad type fields in {r['sample_path']}")
        stem = os.path.basename(r["sample_path"])[:-4]
        if r["sample_path"] != f"samples/{dataset_id}/{series_id}/{stem}.f64":
            fail(f"unexpected sample_path {r['sample_path']}")
        m = members.get(stem + ".mat")
        if m is None or r["source_file"] != stem + ".mat":
            fail(f"{stem}: not a pinned member")
        a, b, sp, ld = stem.split("_")
        grid.add((a + b, int(sp), int(ld)))
        mat = open(os.path.join(mat_dir, stem + ".mat"), "rb").read()
        if len(mat) != int(m["size"]) or hashlib.sha256(mat).hexdigest() != m["sha256"]:
            fail(f"{stem}: MAT size/sha256 differs from publisher pin")
        try:
            expect = temperature_column(mat)
        except (ValueError, zlib.error, struct.error, StopIteration, IndexError) as e:
            fail(f"{stem}: independent decode failed: {e}")
        got = open(os.path.join(data_root, r["sample_path"]), "rb").read()
        if got != expect:
            fail(f"{stem}: sample bytes differ from independent decode")
        if len(got) != r["sample_size_bytes"] or r["value_count"] != ROWS or len(got) != 8 * ROWS:
            fail(f"{stem}: size/value_count mismatch")
        digest = hashlib.sha256(got).hexdigest()
        if r.get("sha256") != digest:
            fail(f"{stem}: index sha256 mismatch")
        if digest in hashes:
            fail(f"{stem}: duplicate of {hashes[digest]}")
        hashes[digest] = stem
        vals = array.array("d")
        vals.frombytes(got)
        if sys.byteorder != "little":
            vals.byteswap()
        if not all(math.isfinite(v) for v in vals):
            fail(f"{stem}: non-finite")
        lo, hi = min(vals), max(vals)
        if r["min"] != lo or r["max"] != hi:
            fail(f"{stem}: index min/max {r['min']}/{r['max']} != stored {lo}/{hi}")
        if not (5.0 <= lo and hi <= 90.0):
            fail(f"{stem}: temperature {lo}..{hi} outside 5..90 degC")
        cnt = collections.Counter(vals)
        top = cnt.most_common(1)[0][1] / len(vals)
        if len(cnt) < 20 or top >= 0.80 or hi - lo < 0.3:
            fail(f"{stem}: degenerate ({len(cnt)} distinct, mode {top:.3f}, span {hi - lo:.3f})")
        pooled.update(cnt)
        total_bytes += len(got)
        total_values += len(vals)
        print(f"ok {stem}: {lo:.6f}..{hi:.6f} distinct={len(cnt)} mode={top:.3f}")
    if len(grid) != EXPECT_FILES or {g[1] for g in grid} != set(range(1, 9)) or {g[2] for g in grid} != {0, 1} \
            or len({g[0] for g in grid}) != 8:
        fail("motor state x speed x load grid is not the full 8 x 8 x 2")
    step, off, resid = fit_lattice(pooled)
    if abs(step / REF_STEP - 1) > 5e-4 or resid > 0.01:
        fail(f"no common lattice: step {step:.9f} (ref {REF_STEP}), max residual {resid:.4f} code")
    print(f"lattice ok: {len(pooled)} distinct values pooled, step {step:.9f} degC, offset {off % step:.6f}, "
          f"max residual {resid:.5f} code")
    man = tomllib.load(open(manifest_path, "rb"))
    if man.get("dataset_id") != dataset_id:
        fail("manifest dataset_id")
    ser = [s for s in man.get("series", []) if s.get("id") == series_id]
    if len(ser) != 1 or ser[0].get("sample_count") != len(rows) or ser[0].get("total_size_bytes") != total_bytes:
        fail(f"manifest totals differ: realized {len(rows)} samples / {total_bytes} B")
    print(f"verify ok: {len(rows)} samples, {total_values} values, {total_bytes} B")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    elif len(sys.argv) == 8:
        main(*sys.argv[1:])
    else:
        fail(__doc__)
