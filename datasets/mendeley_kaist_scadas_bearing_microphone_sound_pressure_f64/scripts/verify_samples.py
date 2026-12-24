#!/usr/bin/env python3
"""Independent verifier for the KAIST microphone sound-pressure samples.

Does not import the build module. Re-reads acoustic.zip with its own local-header
walker (raw zlib inflate + CRC-32, entry count checked against the end-of-central-
directory record), re-locates Signal.y_values.values with its own path-following
MAT v5 reader, and checks every emitted sample byte-for-byte plus the lattice,
non-degeneracy, index and manifest totals.

usage: verify_samples.py --selftest
       verify_samples.py <acoustic.zip> <samples.jsonl> <manifest.toml> <data_root> <dataset_id> <series_id>
"""
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zlib

N_VALUES = 3072000
INCREMENT = 1.953125e-05
SCALE = 40960.0
ACOUSTIC_SHA256 = "5dd1371ccec00729498e2d151df13593f6400fdced8895481ff6a8a945a5962f"


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


# ---- zip: local-header walk ---------------------------------------------------
def walk_zip(blob):
    eocd = blob.rfind(b"PK\x05\x06")
    if eocd < 0:
        fail("no end-of-central-directory record")
    total_entries = struct.unpack_from("<H", blob, eocd + 10)[0]
    cd_off = struct.unpack_from("<I", blob, eocd + 16)[0]
    out = []
    p = 0
    while p < cd_off:
        sig, _v, flag, meth, _t, _d, crc, cs, us, nl, el = struct.unpack_from("<IHHHHHIIIHH", blob, p)
        if sig != 0x04034B50:
            fail(f"bad local header at {p}")
        if flag & 0x08:
            fail("inner zip uses data descriptors; walker expects sizes in local headers")
        name = blob[p + 30:p + 30 + nl].decode("utf-8")
        d = p + 30 + nl + el
        comp = blob[d:d + cs]
        if meth == 8:
            raw = zlib.decompressobj(-15).decompress(comp)
        elif meth == 0:
            raw = comp
        else:
            fail(f"unsupported method {meth} for {name}")
        if len(raw) != us or zlib.crc32(raw) != crc:
            fail(f"size/CRC mismatch for {name}")
        out.append((name, raw))
        p = d + cs
    if len(out) != total_entries:
        fail(f"local entries {len(out)} != central directory entries {total_entries}")
    return out


# ---- MAT v5: path-following reader ----------------------------------------------
class Cursor:
    def __init__(self, buf, pos):
        self.buf, self.pos = buf, pos

    def elem(self):
        t, n = struct.unpack_from("<II", self.buf, self.pos)
        if t & 0xFFFF0000:
            off, t, n, adv = self.pos + 4, t & 0xFFFF, t >> 16, 8
        else:
            off, adv = self.pos + 8, 8 + n + ((-n) % 8)
        self.pos += adv
        return t, off, n


def matrix_header(buf, off):
    """Return (class, flags, dims, name, cursor at first data subelement)."""
    c = Cursor(buf, off)
    t, o, n = c.elem()
    flags = struct.unpack_from("<I", buf, o)[0]
    t, o, n = c.elem()
    dims = struct.unpack_from("<%di" % (n // 4), buf, o)
    t, o, n = c.elem()
    name = buf[o:o + n].decode("latin-1")
    return flags & 0xFF, flags, dims, name, c


def struct_field(buf, off, field):
    """Locate field of a 1x1 struct miMATRIX body at off; return (body_off, nbytes)."""
    cls, _f, dims, _n, c = matrix_header(buf, off)
    if cls != 2 or tuple(dims) != (1, 1):
        fail(f"expected 1x1 struct when looking for {field!r}")
    t, o, n = c.elem()
    flen = struct.unpack_from("<i", buf, o)[0]
    t, o, n = c.elem()
    names = [buf[o + i * flen:o + (i + 1) * flen].rstrip(b"\0").decode() for i in range(n // flen)]
    if field not in names:
        fail(f"field {field!r} missing (have {names})")
    for nm in names:
        t, o, n = c.elem()
        if t != 14:
            fail("struct member not miMATRIX")
        if nm == field:
            return o, n
    fail("unreachable")


def scalar_value(buf, off):
    cls, _f, _d, _n, c = matrix_header(buf, off)
    t, o, n = c.elem()
    fmt = {9: "d", 5: "i", 6: "I", 2: "B", 3: "h", 4: "H", 7: "f"}[t]
    return struct.unpack_from("<" + fmt, buf, o)[0]


def y_values(mat):
    if not mat.startswith(b"MATLAB 5.0") or mat[126:128] != b"IM":
        fail("bad MAT header")
    c = Cursor(mat, 128)
    t, o, n = c.elem()
    buf = mat
    if t == 15:
        zo, zn = o, n
        buf = zlib.decompress(mat[o:o + n])
        t, o, n = Cursor(buf, 0).elem()
    if t != 14:
        fail("first variable is not miMATRIX")
    end = zo + zn if buf is not mat else c.pos  # miCOMPRESSED is not padded
    if len(mat) - end >= 8 or any(mat[end:]):
        fail("more than one top-level variable")
    cls, _f, _d, name, _c = matrix_header(buf, o)
    if name != "Signal":
        fail(f"variable is {name!r}, not Signal")
    xo, _ = struct_field(buf, o, "x_values")
    inc = scalar_value(buf, struct_field(buf, xo, "increment")[0])
    nv = scalar_value(buf, struct_field(buf, xo, "number_of_values")[0])
    if inc != INCREMENT or nv != N_VALUES:
        fail(f"x_values increment/number {inc}/{nv}")
    yo, _ = struct_field(buf, o, "y_values")
    vo, _ = struct_field(buf, yo, "values")
    cls, flags, dims, _n, c = matrix_header(buf, vo)
    if cls != 6 or flags & 0x0800 or sorted(dims) != [1, N_VALUES]:
        fail(f"values class/dims {cls}/{dims}")
    t, o2, n2 = c.elem()
    if t != 9 or n2 != 8 * N_VALUES:
        fail(f"values storage type {t} nbytes {n2}")
    return buf[o2:o2 + n2]


# ---- value checks -----------------------------------------------------------------
def check_values(data, label):
    n = len(data) // 8
    vals = struct.unpack("<%dd" % n, data)
    lsb = 1.0 / SCALE
    counts = {}
    for x in vals:
        if not math.isfinite(x):
            fail(f"{label}: non-finite value")
        k = round(x * SCALE)
        if k * lsb != x:
            fail(f"{label}: {x!r} off the 1/40960 Pa lattice")
        counts[k] = counts.get(k, 0) + 1
    distinct = len(counts)
    mode = max(counts.values()) / n
    mean = sum(vals) / n
    rms = math.sqrt(sum(v * v for v in vals) / n)
    if distinct < 1000 or mode > 0.05:
        fail(f"{label}: degenerate (distinct={distinct}, mode share={mode:.4f})")
    if not (0.005 <= rms <= 50.0):
        fail(f"{label}: implausible RMS {rms} Pa")
    # changes between consecutive samples: a stuck or decimated channel would fail
    changes = sum(1 for a, b in zip(vals, vals[1:]) if a != b)
    if changes < 0.5 * n:
        fail(f"{label}: only {changes} value changes")
    return {"min": min(vals), "max": max(vals), "distinct": distinct, "mode_share": mode,
            "mean": mean, "rms": rms}


def verify(acoustic, index_path, manifest_path, data_root, dataset_id, series_id):
    blob = open(acoustic, "rb").read()
    if hashlib.sha256(blob).hexdigest() != ACOUSTIC_SHA256:
        fail("acoustic.zip sha256 differs from the publisher pin")
    members = [(nm, raw) for nm, raw in walk_zip(blob) if not nm.endswith("/")]
    for nm, _ in members:
        if not nm.lower().endswith(".mat"):
            fail(f"unexpected member {nm}")
    expected = {}
    for nm, raw in members:
        stem = nm.rsplit("/", 1)[-1][:-4]
        expected[stem] = y_values(raw)
    rows = [json.loads(line) for line in open(index_path, encoding="utf-8") if line.strip()]
    if len(rows) != len(expected):
        fail(f"index rows {len(rows)} != MAT members {len(expected)}")
    seen_paths, digests, total = set(), set(), 0
    for r in rows:
        for k, v in (("dataset_id", dataset_id), ("series_id", series_id), ("numeric_kind", "float"),
                     ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                     ("float_format", "ieee754"), ("value_count", N_VALUES),
                     ("sample_size_bytes", 8 * N_VALUES)):
            if r.get(k) != v:
                fail(f"index field {k}={r.get(k)!r} expected {v!r}")
        sp = r["sample_path"]
        if sp in seen_paths:
            fail(f"duplicate sample_path {sp}")
        seen_paths.add(sp)
        stem = os.path.basename(sp)[:-4]
        if stem not in expected or not sp.endswith(".f64"):
            fail(f"sample {sp} does not correspond to a MAT member")
        data = open(os.path.join(data_root, sp), "rb").read()
        if data != expected[stem]:
            fail(f"{sp}: bytes differ from re-derived Signal.y_values.values")
        dg = hashlib.sha256(data).hexdigest()
        if dg in digests:
            fail(f"{sp}: duplicate payload")
        digests.add(dg)
        st = check_values(data, stem)
        if r.get("min") != st["min"] or r.get("max") != st["max"]:
            fail(f"{sp}: index min/max differ from stored values")
        total += len(data)
        print(f"ok {stem}: min={st['min']} max={st['max']} rms={st['rms']:.4f} mean={st['mean']:.5f} "
              f"distinct={st['distinct']} mode={st['mode_share']:.4f}")
    with open(manifest_path, "rb") as f:
        man = tomllib.load(f)
    ser = [s for s in man["series"] if s["id"] == series_id]
    if len(ser) != 1:
        fail("series missing from manifest")
    s = ser[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    files = [f for f in os.listdir(os.path.join(data_root, s["output_path"]))]
    if len(files) != len(rows):
        fail("stray files in the output directory")
    print(f"verify ok: samples={len(rows)} total_bytes={total}")


def selftest():
    # minimal synthetic MAT: Signal{x_values{increment,number_of_values}, y_values{values}}
    global N_VALUES, INCREMENT
    N_VALUES, INCREMENT = 2000, 0.5

    def el(t, b):
        if t != 14 and 0 < len(b) <= 4:
            return struct.pack("<HH", t, len(b)) + b.ljust(4, b"\0")
        return struct.pack("<II", t, len(b)) + b + b"\0" * ((-len(b)) % 8)

    def mx(cls, dims, name, body):
        return el(14, el(6, struct.pack("<II", cls, 0)) + el(5, struct.pack("<2i", *dims)) + el(1, name) + body)

    def st(fields, vals, name=b""):
        fl = b"".join(f.ljust(16, b"\0") for f in fields)
        return mx(2, (1, 1), name, el(5, struct.pack("<i", 16)) + el(1, fl) + b"".join(vals))

    vals = [((i * 7919) % 4001 - 2000) * (1.0 / SCALE) for i in range(N_VALUES)]
    raw = struct.pack("<%dd" % N_VALUES, *vals)
    sig = st([b"x_values", b"y_values"], [
        st([b"increment", b"number_of_values"], [mx(6, (1, 1), b"", el(9, struct.pack("<d", 0.5))),
                                                 mx(6, (1, 1), b"", el(5, struct.pack("<i", N_VALUES)))]),
        st([b"quantity", b"values"], [mx(4, (1, 2), b"", el(16, b"Pa")), mx(6, (N_VALUES, 1), b"", el(9, raw))]),
    ], name=b"Signal")
    mat = b"MATLAB 5.0 MAT-file".ljust(116, b" ") + b"\0" * 8 + b"\x00\x01IM" + sig
    assert y_values(mat) == raw
    z = zlib.compress(sig)
    matc = mat[:128] + struct.pack("<II", 15, len(z)) + z + b"\0" * ((-len(z)) % 8)
    assert y_values(matc) == raw
    check_values(raw, "synthetic")
    # zip walk with two deflated members
    import io
    import zipfile
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.mat", mat)
        zf.writestr("b.mat", matc)
    got = walk_zip(bio.getvalue())
    assert [n for n, _ in got] == ["a.mat", "b.mat"] and got[0][1] == mat
    bad = bytearray(raw)
    bad[0:8] = struct.pack("<d", 1e-9)
    try:
        check_values(bytes(bad), "bad")
        raise AssertionError("off-lattice accepted")
    except SystemExit:
        pass
    print("verify selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        verify(*sys.argv[1:7])
