#!/usr/bin/env python3
"""Synthetic C3D self-test for scripts/c3d.py and scripts/verify_residuals.py.

Writes Intel float-format C3D files in memory (header, locked parameter
records, POINT/ANALOG groups, interleaved point + analog frames), then checks
that both independent decoders recover the exact residual bytes, and that
wrong scale / rate / truncation / non-zero camera mask are rejected.
"""
import os
import random
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import c3d  # noqa: E402
import verify_residuals as vr  # noqa: E402

def param_records(groups):
    """groups: list of (gid, gname, [(pname, dtype, dims, data_bytes)])"""
    out = bytearray()
    for gid, gname, plist in groups:
        nm = gname.encode()
        rec = struct.pack("<bb", len(nm), -gid) + nm
        desc = b"grp"
        rest = struct.pack("<b", len(desc)) + desc
        rec += struct.pack("<h", 2 + len(rest)) + rest
        out += rec
        for pname, dtype, dims, data in plist:
            nm = pname.encode()
            rec = struct.pack("<bb", -len(nm), gid) + nm  # locked (negative length)
            body = struct.pack("<bB", dtype, len(dims)) + bytes(dims) + data + struct.pack("<b", 0)
            rec += struct.pack("<h", 2 + len(body)) + body
            out += rec
    out += struct.pack("<bb", 0, 0)
    return out

def make(npts, aused, spf, nframes, labels, ws, scale=-0.01, rate=200.0):
    lw = 4
    lab = b"".join(l.encode().ljust(lw) for l in labels)
    groups = [
        (1, "POINT", [
            ("USED", 2, [], struct.pack("<h", npts)),
            ("SCALE", 4, [], struct.pack("<f", scale)),
            ("RATE", 4, [], struct.pack("<f", rate)),
            ("FRAMES", 2, [], struct.pack("<h", nframes)),
            ("DATA_START", 2, [], struct.pack("<h", 4)),
            ("LABELS", -1, [lw, npts], lab),
        ]),
        (2, "ANALOG", [
            ("USED", 2, [], struct.pack("<h", aused)),
            ("RATE", 4, [], struct.pack("<f", rate * spf)),
        ]),
    ]
    prm = bytes([0, 0, 2, 84]) + param_records(groups)
    prm = prm.ljust(1024, b"\0")
    hdr = bytearray(512)
    hdr[0] = 2; hdr[1] = 0x50
    struct.pack_into("<5H", hdr, 2, npts, aused * spf, 1, nframes, 10)
    struct.pack_into("<f", hdr, 12, scale)
    struct.pack_into("<H", hdr, 16, 4)
    struct.pack_into("<H", hdr, 18, spf)
    struct.pack_into("<f", hdr, 20, rate)
    data = bytearray()
    k = 0
    for f in range(nframes):
        for p in range(npts):
            data += struct.pack("<4f", random.random(), 1.0, 2.0, ws[k]); k += 1
        data += struct.pack(f"<{aused*spf}f", *([7.5] * (aused * spf)))
    return bytes(hdr) + prm + bytes(data)

random.seed(1)
npts, aused, spf, nf = 13, 24, 5, 37
ws = []
exp = bytearray()
for i in range(npts * nf):
    r = random.random()
    if r < 0.2:
        ws.append(-1.0); exp.append(255)
    else:
        v = random.randint(0, 254); ws.append(float(v)); exp.append(v)
buf = make(npts, aused, spf, nf, ["*%d" % i for i in range(npts)], ws)
h = c3d.parse_header_and_params(buf)
lay = c3d.layout(h, len(buf))
assert lay["used"] == 13 and lay["analog_words"] == 120 and lay["nframes"] == 37, lay
assert lay["stride"] == 4 * (52 + 120)
assert lay["labels"] == ["*%d" % i for i in range(npts)], lay["labels"]
out, ninv, vmax, n255 = c3d.residual_bytes(buf, lay)
assert out == exp, "residual mismatch"
assert ninv == exp.count(255) - sum(1 for w in ws if w == 255.0)
print("roundtrip ok", ninv)
# rejections
for bad, why in [
    (make(npts, aused, spf, nf, ["*%d" % i for i in range(npts)], ws, scale=-0.1), "scale"),
    (make(npts, aused, spf, nf, ["*%d" % i for i in range(npts)], ws, scale=0.01), "intscale"),
    (make(npts, aused, spf, nf, ["*%d" % i for i in range(npts)], ws, rate=100.0), "rate"),
    (make(npts, aused, spf, nf, ["*%d" % i for i in range(npts)], ws)[:-10], "short"),
]:
    try:
        c3d.layout(c3d.parse_header_and_params(bad), len(bad))
    except c3d.C3DError as e:
        print("rejected", why, "->", e)
    else:
        raise SystemExit("not rejected: " + why)
ws2 = list(ws); ws2[5] = float(256 + 3)
b2 = make(npts, aused, spf, nf, ["*%d" % i for i in range(npts)], ws2)
try:
    c3d.residual_bytes(b2, c3d.layout(c3d.parse_header_and_params(b2), len(b2)))
except c3d.C3DError as e:
    print("rejected mask ->", e)
else:
    raise SystemExit("mask not rejected")
assert vmax == max(w for w in ws if w >= 0) and n255 == 0

# Independent verifier decoder on the same bytes (and on a no-analog file).
with tempfile.TemporaryDirectory() as td:
    fp = os.path.join(td, "t.c3d")
    with open(fp, "wb") as fh:
        fh.write(buf)
    out2, nfr, np2, ninv2, vmax2 = vr.derive(fp)
    assert bytes(out2) == bytes(exp) and nfr == nf and np2 == npts and ninv2 == ninv and vmax2 == vmax
    ws3 = [float(random.randint(0, 60)) for _ in range(5 * 11)]
    b3 = make(5, 0, 0, 11, ["*%d" % i for i in range(5)], ws3)
    with open(fp, "wb") as fh:
        fh.write(b3)
    out3 = vr.derive(fp)[0]
    lay3 = c3d.layout(c3d.parse_header_and_params(b3), len(b3))
    assert lay3["stride"] == 4 * 20
    assert bytes(out3) == bytes(c3d.residual_bytes(b3, lay3)[0]) == bytes(int(w) for w in ws3)
    lab = make(npts, aused, spf, nf, ["TAIL"] + ["*%d" % i for i in range(1, npts)], ws)
    with open(fp, "wb") as fh:
        fh.write(lab)
    try:
        vr.derive(fp)
    except SystemExit as e:
        print("verifier rejected labelled ->", e)
    else:
        raise SystemExit("labelled not rejected by verifier")
print("selftest ok")
