"""Independent verifier for the UORED bearing-microphone samples.

Re-derives every sample from the downloaded MAT files with its own MAT v5
walker (not scripts/uored.py), byte-compares the outputs, recomputes index
statistics from the stored float64, re-checks the row-0 speed/load markers,
fits the ADC lattice from scratch over all files (cumulative-gap code
assignment, no reference offset), and checks non-degeneracy, clipping, the
60-recording grid minus the two DC-biased exclusions, and manifest totals.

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

ROWS, COLS, MCOL = 420_000, 5, 1  # MCOL: 0-based column index of the microphone
EXPECT_FILES = 60
# Healthy recordings with a DC-biased microphone (|mean| >> every other file);
# re-checked independently below and required to be absent from the index.
EXCLUDED = ("H_19_0", "H_2_0")
DC_LIMIT, DC_EXCLUDE_MIN = 0.1, 0.25
EXPECT_SAMPLES = EXPECT_FILES - len(EXCLUDED)
REF_STEP = 0.00032877  # V per code, from the authoring probe (5 files)
# fault letter -> bearings; healthy runs are state 0 of all 20 bearings
GRID = {"H": (range(1, 21), (0,)), "I": (range(1, 6), (1, 2)), "O": (range(6, 11), (1, 2)),
        "B": (range(11, 16), (1, 2)), "C": (range(16, 21), (1, 2))}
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


def matrix_columns(mat_bytes, var):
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
    if [f[0] for f in found] != [var]:
        raise ValueError(f"variables {[f[0] for f in found]}, want exactly [{var!r}]")
    _n, flags, dims, rest = found[0]
    if flags & 0xFF != 6 or flags & 0x800 or dims != [ROWS, COLS] or len(rest) != 1:
        raise ValueError(f"{var!r} class {flags & 0xFF} dims {dims} parts {len(rest)}")
    typ, real = rest[0]
    if typ != 9 or len(real) != ROWS * COLS * 8:
        raise ValueError(f"real part type {typ} len {len(real)}")
    return [bytes(real[c * ROWS * 8:(c + 1) * ROWS * 8]) for c in range(COLS)]


def selftest():
    n_rows = 64
    vals = [float(i) for i in range(n_rows * COLS)]
    real = struct.pack(f"<{len(vals)}d", *vals)
    def el(t, b):
        return struct.pack("<II", t, len(b)) + b + b"\0" * ((-len(b)) % 8)
    body = (el(6, struct.pack("<II", 6, 0)) + el(5, struct.pack("<ii", n_rows, COLS))
            + struct.pack("<HH", 1, 4) + b"O_72" + el(9, real))
    z = zlib.compress(struct.pack("<II", 14, len(body)) + body)
    mat = b"MATLAB 5.0 MAT-file selftest".ljust(124, b" ") + b"\x00\x01IM" + struct.pack("<II", 15, len(z)) + z
    decoy = el(14, el(6, struct.pack("<II", 6, 0)) + el(5, struct.pack("<ii", 1, 1))
               + struct.pack("<HH", 1, 1) + b"z\0\0\0" + el(9, struct.pack("<d", 9.0)))
    global ROWS
    saved, ROWS = ROWS, n_rows
    try:
        got = matrix_columns(mat, "O_72")[MCOL]
        assert got == struct.pack(f"<{n_rows}d", *vals[MCOL * n_rows:(MCOL + 1) * n_rows]), "column slice"
        for label, bad, var in (("truncated", mat[:-40], "O_72"), ("wrong name", mat, "O_7_2"),
                                ("extra variable", mat + decoy, "O_72")):
            try:
                matrix_columns(bad, var)
                raise AssertionError(f"{label} MAT accepted")
            except (ValueError, zlib.error):
                pass
    finally:
        ROWS = saved
    ks = [k for k in range(-1900, -1870) if k % 7] + [-5, 0, 3, 9] + list(range(1700, 1773, 3))
    lat = [0.0000679 + 0.00032877 * k for k in ks]
    step, off, resid = fit_lattice([round(v, 6) for v in lat])
    assert abs(step / 0.00032877 - 1) < 1e-4 and resid < 0.005, (step, resid)
    _s, _o, resid = fit_lattice([round(v, 6) for v in lat] + [0.0000679 + 0.00032877 * 10.4])
    assert resid > 0.3, "off-lattice value not detected"
    print("verify selftest ok: independent MAT walker (miCOMPRESSED, small name tags), lattice fit")


def fit_lattice(values):
    """Least-squares affine lattice fit over the distinct values."""
    vs = sorted(values)
    diffs = [b - a for a, b in zip(vs, vs[1:])]
    def lsq(ks, xs):
        mk, mv = sum(ks) / len(ks), sum(xs) / len(xs)
        sxx = sum((k - mk) ** 2 for k in ks)
        st = sum((k - mk) * (v - mv) for k, v in zip(ks, xs)) / sxx
        return st, mv - st * mk

    step = min(d for d in diffs if d > 1e-4)  # one code (6-dp rounded)
    ks = [0]
    for i, d in enumerate(diffs):
        # small gaps are assigned by per-gap rounding; before bridging a wide gap
        # the step is re-fitted on the codes assigned so far
        if d > 20 * step and len(set(ks)) >= 10:
            step, _ = lsq(ks, vs[:len(ks)])
        ks.append(ks[-1] + round(d / step))
    step, off = lsq(ks, vs)
    resid = max(abs((v - off) / step - round((v - off) / step)) for v in vs)
    return step, off, resid


def main(members_tsv, mat_dir, index_path, manifest_path, data_root, dataset_id, series_id):
    lines = [ln.rstrip("\n").split("\t") for ln in open(members_tsv, encoding="utf-8")
             if ln.strip() and not ln.startswith("#")]
    members = {r[0]: dict(zip(lines[0], r)) for r in lines[1:]}
    if len(members) != EXPECT_FILES:
        fail(f"{len(members)} pinned members")
    rows = [json.loads(ln) for ln in open(index_path, encoding="utf-8") if ln.strip()]
    if len(rows) != EXPECT_SAMPLES:
        fail(f"index has {len(rows)} rows, expected {EXPECT_SAMPLES}")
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
        f, b, st = stem.split("_")
        if f not in GRID or int(b) not in GRID[f][0] or int(st) not in GRID[f][1]:
            fail(f"{stem}: not a valid fault/bearing/state label")
        grid.add((f, int(b), int(st)))
        mat = open(os.path.join(mat_dir, stem + ".mat"), "rb").read()
        if len(mat) != int(m["size"]) or hashlib.sha256(mat).hexdigest() != m["sha256"]:
            fail(f"{stem}: MAT size/sha256 differs from publisher pin")
        try:
            cols = matrix_columns(mat, stem)
            expect = cols[MCOL]
            rpm = array.array("d", cols[2])
            load = array.array("d", cols[3])
            if sys.byteorder != "little":
                rpm.byteswap(); load.byteswap()
            if any(rpm[1:]) or any(load[1:]) or not 1500 <= rpm[0] <= 2500 \
                    or load[0] != (0.0 if f == "B" else 400.0):
                raise ValueError(f"speed/load markers rpm={rpm[0]} load={load[0]}")
            if r.get("speed_marker_rpm") != rpm[0] or r.get("load_marker_n") != load[0]:
                raise ValueError("index speed/load markers differ")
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
        mean = math.fsum(vals) / len(vals)
        if abs(mean) > DC_LIMIT:
            fail(f"{stem}: DC offset {mean:+.4f} V exceeds {DC_LIMIT} V")
        if r["min"] != lo or r["max"] != hi:
            fail(f"{stem}: index min/max {r['min']}/{r['max']} != stored {lo}/{hi}")
        if not (-11.0 < lo < 0 < hi < 11.0):
            fail(f"{stem}: microphone {lo}..{hi} V not a zero-centred signal inside the +-10.8 V ADC span")
        cnt = collections.Counter(vals)
        top = cnt.most_common(1)[0][1] / len(vals)
        if len(cnt) < 100 or top >= 0.5 or hi - lo < 0.03:
            fail(f"{stem}: degenerate ({len(cnt)} distinct, mode {top:.3f}, span {hi - lo:.4f})")
        if (cnt[lo] + cnt[hi]) / len(vals) > 0.001:
            fail(f"{stem}: clipped (values pile up at min/max)")
        if r.get("distinct_values") != len(cnt):
            fail(f"{stem}: index distinct_values mismatch")
        pooled.update(cnt)
        total_bytes += len(got)
        total_values += len(vals)
        print(f"ok {stem}: {lo:.6f}..{hi:.6f} distinct={len(cnt)} mode={top:.3f}")
    for stem in EXCLUDED:
        if (tuple(int(x) if i else x for i, x in enumerate(stem.split("_")))) in grid:
            fail(f"{stem}: excluded recording present in the index")
        mat = open(os.path.join(mat_dir, stem + ".mat"), "rb").read()
        if hashlib.sha256(mat).hexdigest() != members[stem + ".mat"]["sha256"]:
            fail(f"{stem}: MAT sha256 differs from publisher pin")
        ex = array.array("d", matrix_columns(mat, stem)[MCOL])
        if sys.byteorder != "little":
            ex.byteswap()
        ex_mean = math.fsum(ex) / len(ex)
        if abs(ex_mean) < DC_EXCLUDE_MIN:
            fail(f"{stem}: excluded for DC offset but mean is {ex_mean:+.4f} V")
        print(f"excluded {stem}: mean {ex_mean:+.4f} V, {min(ex):.6f}..{max(ex):.6f} (DC-biased microphone)")
    want = {(f, b, s) for f, (bs, ss) in GRID.items() for b in bs for s in ss}
    want -= {tuple(int(x) if i else x for i, x in enumerate(stem.split("_"))) for stem in EXCLUDED}
    if grid != want:
        fail(f"recording grid differs from the 18 healthy + 4 x 5 x 2 faulty set: {sorted(grid ^ want)[:6]}")
    step, off, resid = fit_lattice(pooled)
    if abs(step / REF_STEP - 1) > 5e-4 or resid > 0.01:
        fail(f"no common lattice: step {step:.10f} (ref {REF_STEP}), max residual {resid:.4f} code")
    print(f"lattice ok: {len(pooled)} distinct values pooled, step {step:.10f} V, offset {off % step:.8f}, "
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
