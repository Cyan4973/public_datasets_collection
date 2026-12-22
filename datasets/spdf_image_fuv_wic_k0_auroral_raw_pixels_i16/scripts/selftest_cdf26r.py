#!/usr/bin/env python3
"""Self-test of cdf26r.py on synthetic CDF v2.6 rVariable files.

Writes small in-memory CDFs (CDR, GDR with rDimSizes, rVDR chain, VXR trees,
VVRs, ADR/AgrEDR attributes) and checks that the reader returns the exact
records for: multiple VVRs, a pre-allocated block extending past MaxRec, a
nested VXR, a chained VXR, a block entirely beyond MaxRec, and attributes;
and that it rejects truncation, record gaps, short VVRs, CVVRs, compressed
and sparse variables, zVariables, and a bad magic.
"""

import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdf26r import CDF, CDFError  # noqa: E402

SIZES = {2: 2, 4: 4, 31: 8, 45: 8, 51: 1, 52: 1}
CODES = {2: "h", 4: "i", 31: "d", 45: "d"}


def i32(*v):
    return struct.pack(">%di" % len(v), *v)


class W:
    def __init__(self):
        self.b = bytearray()

    def put(self, data):
        off = len(self.b)
        self.b += data
        return off

    def patch(self, off, data):
        self.b[off:off + len(data)] = data


def make_cdf(rdims, variables, attrs=(), mode="flat", zvars=0, magic2=0x0000FFFF):
    """variables: list of dicts {name, dt, varys, max_rec, flags, srec,
    blocks: [(first, last, payload_bytes)]}; payload must hold last-first+1
    records. mode: flat | nested | chain | cvvr."""
    w = W()
    w.put(struct.pack(">II", 0xCDF26002, magic2))
    cdr = w.put(i32(0x130, 1, 0, 2, 6, 1, 3, 0, 0, 0, 7, -1, -1) + b"\0" * (0x130 - 52))
    nd = len(rdims)
    gdr = w.put(i32(60 + 4 * nd, 2, 0, 0, 0, 0, len(variables), len(attrs),
                    max(v["max_rec"] for v in variables), nd, zvars, 0, 0, -1, -1) + i32(*rdims))
    w.patch(cdr + 8, i32(gdr))
    vdr_offs = []
    for num, v in enumerate(variables):
        name = v["name"].encode().ljust(64, b"\0")
        rec = i32(0, 3, 0, v["dt"], v["max_rec"], 0, 0, v.get("flags", 1), v.get("srec", 0),
                  0, -1, -1, 1, num, -1, 0) + name + i32(*v["varys"])
        rec = i32(len(rec) + 0)[0:0] + rec
        off = w.put(rec)
        w.patch(off, i32(len(rec)))
        vdr_offs.append(off)
    for a, b in zip(vdr_offs, vdr_offs[1:]):
        w.patch(a + 8, i32(b))
    w.patch(gdr + 8, i32(vdr_offs[0]))
    for v, voff in zip(variables, vdr_offs):
        leaves = []
        for first, last, payload in v["blocks"]:
            if mode == "cvvr" and v.get("cvvr"):
                off = w.put(i32(16 + len(payload), 13, 0, len(payload)) + payload)
            else:
                off = w.put(i32(8 + len(payload), 7) + payload)
            leaves.append((first, last, off))

        def vxr(entries, nent=None):
            nent = nent or len(entries)
            f = [e[0] for e in entries] + [-1] * (nent - len(entries))
            l_ = [e[1] for e in entries] + [-1] * (nent - len(entries))
            o = [e[2] for e in entries] + [0] * (nent - len(entries))
            return w.put(i32(20 + 12 * nent, 6, 0, nent, len(entries)) + i32(*f) + i32(*l_) + i32(*o))

        if mode == "nested" and len(leaves) > 1:
            inner = vxr(leaves[1:], nent=4)
            head = vxr([leaves[0], (leaves[1][0], leaves[-1][1], inner)])
        elif mode == "chain" and len(leaves) > 1:
            head = vxr(leaves[:1])
            nxt = vxr(leaves[1:])
            w.patch(head + 8, i32(nxt))
        else:
            head = vxr(leaves, nent=max(1, len(leaves)))
        w.patch(voff + 20, i32(head))
    # attributes: list of (attr_name, var_index, dt, values)
    adr_offs = []
    for an, (aname, entries) in enumerate(attrs):
        nm = aname.encode().ljust(64, b"\0")
        a = w.put(i32(116, 4, 0, 0, 2, an, len(entries), len(entries) - 1, 0, 0, 0, -1, 0) + nm)
        adr_offs.append(a)
        prev = None
        for vi, dtype, val in entries:
            if dtype in (51, 52):
                raw = val.encode()
                ne = len(raw)
            else:
                raw = struct.pack(">%d%s" % (len(val), CODES[dtype]), *val)
                ne = len(val)
            e = w.put(i32(48 + len(raw), 5, 0, an, dtype, vi, ne, 0, 0, 0, -1, -1) + raw)
            if prev is None:
                w.patch(a + 12, i32(e))
            else:
                w.patch(prev + 8, i32(e))
            prev = e
    for a, b in zip(adr_offs, adr_offs[1:]):
        w.patch(a + 8, i32(b))
    if adr_offs:
        w.patch(gdr + 16, i32(adr_offs[0]))
    w.patch(gdr + 20, i32(len(w.b)))
    return bytes(w.b)


def pix_records(first, n, dims=(4, 3)):
    out = []
    k = dims[0] * dims[1]
    for r in range(first, first + n):
        out.append(struct.pack(">%dh" % k, *[(r * 100 + j) * (-1 if j == 5 else 1) for j in range(k)]))
    return out


def base_vars(alloc_extra=3, split=(0, 1, 5)):
    """PIX: 6 written records (0..5) in blocks [0..0], [1..5+alloc_extra]."""
    recs = pix_records(0, 6 + alloc_extra)
    blocks = []
    a, b, c = split
    blocks.append((a, a, recs[0]))
    blocks.append((b, c + alloc_extra, b"".join(recs[b:c + alloc_extra + 1])))
    ep = [struct.pack(">d", 1000.0 * r) for r in range(6 + alloc_extra)]
    return [
        {"name": "PIX", "dt": 2, "varys": (-1, -1), "max_rec": 5, "blocks": blocks},
        {"name": "EP", "dt": 31, "varys": (0, 0), "max_rec": 5,
         "blocks": [(0, 5 + alloc_extra, b"".join(ep))]},
        {"name": "AXIS", "dt": 2, "varys": (0, -1), "max_rec": 0, "flags": 0,
         "blocks": [(0, 0, struct.pack(">3h", 7, 8, 9))]},
    ], recs


ATTRS = [("FILLVAL", [(0, 2, [-32768]), (1, 31, [-1e31])]),
         ("UNITS", [(0, 51, "digital words")])]


def expect_error(label, data, fn=lambda c: c.read_raw("PIX"), needle=""):
    try:
        c = CDF(data)
        fn(c)
    except CDFError as exc:
        if needle and needle not in str(exc):
            raise AssertionError(f"{label}: wrong error {exc}")
        print(f"ok  {label}: rejected ({exc})")
        return
    raise AssertionError(f"{label}: not rejected")


def main():
    for mode in ("flat", "nested", "chain"):
        vars_, recs = base_vars()
        data = make_cdf((4, 3), vars_, ATTRS, mode=mode)
        c = CDF(data)
        assert c.r_dim_sizes == (4, 3) and c.row_major
        raw, n = c.read_raw("PIX")
        assert n == 6 and raw == b"".join(recs[:6]), mode
        offs = c.record_offsets("PIX")
        assert [data[o:o + 24] for o in offs] == recs[:6]
        assert c.read_values("EP") == [1000.0 * r for r in range(6)]
        assert c.read_values("AXIS") == [7, 8, 9]
        assert c.record_size(c.rvars["AXIS"]) == 6
        assert c.rattr_value("FILLVAL", "PIX") == -32768
        assert c.rattr_value("FILLVAL", "EP") == -1e31
        assert c.rattr_value("UNITS", "PIX") == "digital words"
        assert c.rattr_value("UNITS", "EP") is None
        vals = c.read_values("PIX")
        assert vals[5] == -5 and vals[12] == 100
        print(f"ok  {mode}: 6 records, pre-allocated tail ignored, attributes read")

    # Block entirely beyond MaxRec (pre-allocated, unwritten) is skipped.
    vars_, recs = base_vars(alloc_extra=0)
    extra = pix_records(6, 2)
    vars_[0]["blocks"].append((6, 7, b"".join(extra)))
    c = CDF(make_cdf((4, 3), vars_, ATTRS))
    assert c.read_raw("PIX") == (b"".join(recs[:6]), 6)
    print("ok  block beyond MaxRec skipped")

    # Rejections.
    vars_, _ = base_vars()
    good = make_cdf((4, 3), vars_, ATTRS)
    expect_error("truncated file", good[:-10], needle="eof")
    expect_error("bad magic", b"\xcd\xf3\x00\x01" + good[4:], needle="magic1")
    expect_error("compressed-file magic2", make_cdf((4, 3), vars_, ATTRS, magic2=0xCCCC0001), needle="magic2")
    expect_error("zVariables present", make_cdf((4, 3), vars_, ATTRS, zvars=1), needle="zVariables")

    vars_, recs = base_vars(alloc_extra=0)
    vars_[0]["blocks"][1] = (2, 5, b"".join(recs[2:6]))
    expect_error("record gap", make_cdf((4, 3), vars_, ATTRS), needle="gap")

    vars_, recs = base_vars(alloc_extra=0)
    vars_[0]["blocks"][1] = (1, 5, b"".join(recs[1:5]))  # one record short
    expect_error("short VVR", make_cdf((4, 3), vars_, ATTRS), needle="too short")

    vars_, recs = base_vars(alloc_extra=0)
    vars_[0]["blocks"] = vars_[0]["blocks"][:1]
    expect_error("coverage short of MaxRec", make_cdf((4, 3), vars_, ATTRS), needle="covers")

    vars_, _ = base_vars()
    vars_[0]["cvvr"] = True
    expect_error("CVVR block", make_cdf((4, 3), vars_, ATTRS, mode="cvvr"), needle="CVVR")

    vars_, _ = base_vars()
    vars_[0]["flags"] = 1 | 4
    expect_error("compressed variable flag", make_cdf((4, 3), vars_, ATTRS), needle="compressed")

    vars_, _ = base_vars()
    vars_[0]["srec"] = 1
    expect_error("sparse records", make_cdf((4, 3), vars_, ATTRS), needle="sparse")

    print("selftest_cdf26r: all checks passed")


if __name__ == "__main__":
    main()
