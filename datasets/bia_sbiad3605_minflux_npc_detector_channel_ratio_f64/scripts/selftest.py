"""Offline self-test of the MAT v5 walker and final-iteration extraction.

Writes synthetic Imspector-like 3-D MINFLUX MAT v5 exports (K = 10 and 11,
small and normal name formats) with known values, then checks that
schema.walk() finds the pinned columns, that a SparseReader holding only the
header fragments + bulk ranges reproduces full-file reads, and that schema
deviations (miCOMPRESSED, wrong field order, demoted data type, wrong top-level
order, unexpected K) are refused.

Usage: selftest.py <scratch_dir>
"""
import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mat5  # noqa: E402
import schema  # noqa: E402

CLS = {"double": (6, 9, "d"), "int32": (12, 5, "i"), "int64": (14, 12, "q"), "uint8": (9, 2, "B")}


def el(t, payload, small=False):
    if small and len(payload) <= 4:
        return struct.pack("<HH", t, len(payload)) + payload.ljust(4, b"\0")
    return struct.pack("<II", t, len(payload)) + payload + b"\0" * (mat5.pad8(len(payload)) - len(payload))


def matrix(cls, dims, values, name=b"", small_name=True, demote=False):
    cid, mi, fmt = CLS[cls]
    body = el(6, struct.pack("<II", cid, 0)) + el(5, struct.pack(f"<{len(dims)}i", *dims))
    body += el(1, name, small=small_name)
    if demote:  # MATLAB-style storage of integer-valued doubles as miUINT8
        body += el(2, bytes(int(v) for v in values))
    else:
        body += el(mi, struct.pack(f"<{len(values)}{fmt}", *values))
    return el(14, body)


def struct_matrix(name, fields, small_name=True):
    flen = 4
    body = el(6, struct.pack("<II", 2, 0)) + el(5, struct.pack("<2i", 1, 1)) + el(1, name, small=small_name)
    body += el(5, struct.pack("<i", flen), small=True)
    body += el(1, b"".join(f.encode().ljust(flen, b"\0") for f, _ in fields))
    for _, m in fields:
        body += m
    return el(14, body)


def make(path, n, k, rng, *, small_name=True, swap_fields=False, demote_dcr=False,
         compress_itr=False, swap_top=False):
    truth = {}
    fields = []
    for fname, cls, rank in schema.ITR_FIELDS:
        count = n * k * (3 if rank == 3 else 1)
        dims = [n, k] + ([3] if rank == 3 else [])
        if fname == "itr":
            vals = [col - (k - 10) for col in range(k) for _ in range(n)]  # column-major: last column = 9
        elif fname == "dcr":
            vals = [rng.randint(1, 60) / rng.randint(61, 120) for _ in range(count)]
            truth["dcr_last"] = vals[(k - 1) * n:]
        elif cls == "double":
            vals = [rng.uniform(-1, 1) for _ in range(count)]
        elif cls == "int64":
            vals = [rng.randint(5 * 10**9, 9 * 10**9) for _ in range(count)]
        else:
            vals = [rng.randint(-5, 500) for _ in range(count)]
        fields.append((fname, matrix(cls, dims, vals, demote=(demote_dcr and fname == "dcr"))))
    if swap_fields:
        fields[9], fields[10] = fields[10], fields[9]
    itr = struct_matrix(b"itr", fields, small_name)
    if compress_itr:
        import zlib
        itr = el(15, zlib.compress(itr))
    tops = []
    for vname, cls in schema.TOP_VARS:
        if vname == "vld":
            vals = [1 if rng.random() < 0.9 else 0 for _ in range(n)]
            truth["vld"] = vals
        elif cls == "double":
            vals = [rng.uniform(0, 100) for _ in range(n)]
        else:
            vals = [rng.randint(0, 255) for _ in range(n)]
        tops.append(matrix(cls, [1, n], vals, name=vname.encode(), small_name=small_name))
    if swap_top:
        tops[3], tops[4] = tops[4], tops[3]
    hdr = b"MATLAB 5.0 MAT-file Platform: nt, Created on: synthetic".ljust(116, b" ")
    hdr += b"\0" * 8 + struct.pack("<H", 0x0100) + b"IM"
    with open(path, "wb") as f:
        f.write(hdr + itr + b"".join(tops))
    return truth


def check_valid(path, n, k, truth):
    r = mat5.FileReader(path)
    w = schema.walk(r, r.size)
    assert (w["n"], w["k"]) == (n, k), (w["n"], w["k"])
    itr_last = schema.unpack_le("i", r.read(*w["itr_last"]))
    assert set(itr_last) == {9}, set(itr_last)
    dcr = schema.unpack_le("d", r.read(*w["dcr_last"]))
    assert list(dcr) == truth["dcr_last"]
    assert list(r.read(*w["vld"])) == truth["vld"]
    # sparse view: only header fragments + the three bulk ranges
    frags = {o: r.read(o, ln) for o, ln in w["frags"]}
    for key in ("itr_last", "dcr_last", "vld"):
        o, ln = w[key]
        frags[o] = r.read(o, ln)
    sr = mat5.SparseReader(frags, r.size)
    w2 = schema.walk(sr, r.size)
    assert w2 == w, "sparse walk differs from full-file walk"
    assert sr.read(*w["dcr_last"]) == r.read(*w["dcr_last"])
    try:
        sr.read(w["dcr_last"][0] - 8, 16)
    except mat5.MatError:
        pass
    else:
        raise AssertionError("SparseReader served bytes it does not hold")


def expect_fail(path, n, k, what, **kw):
    make(path, n, k, random.Random(7), **kw)
    r = mat5.FileReader(path)
    try:
        schema.walk(r, r.size)
    except mat5.MatError as e:
        print(f"selftest ok: refused {what}: {e}")
        return
    raise AssertionError(f"walker accepted {what}")


def main():
    scratch = sys.argv[1]
    os.makedirs(scratch, exist_ok=True)
    rng = random.Random(1234)
    for n, k, small in ((37, 10, True), (53, 11, False), (1, 10, True)):
        p = os.path.join(scratch, f"syn_{n}_{k}.mat")
        truth = make(p, n, k, rng, small_name=small)
        check_valid(p, n, k, truth)
        print(f"selftest ok: synthetic N={n} K={k} small_names={small}")
    bad = os.path.join(scratch, "bad.mat")
    expect_fail(bad, 20, 10, "miCOMPRESSED itr", compress_itr=True)
    expect_fail(bad, 20, 10, "swapped itr fields", swap_fields=True)
    expect_fail(bad, 20, 10, "demoted dcr data type", demote_dcr=True)
    expect_fail(bad, 20, 10, "swapped top-level variables", swap_top=True)
    expect_fail(bad, 20, 12, "K=12")
    print("selftest passed")


if __name__ == "__main__":
    main()
