"""Self-test of both DAS/DSK readers on synthetic DSK type-2 files.

Builds small DAS files in BIG-IEEE and LTL-IEEE byte order with a
NON-segregated layout (two directory records, interleaved char/d.p./int
clusters, encoded with positive and negative run-length counts, plus a
reserved record and comment records), writes a single-segment DLA/DSK type-2
plate model with known vertices and plates, and checks that das_dsk.py
(build reader) and verify_dsk.py (independent verify reader) return exactly
the planted values. Also checks that corrupt files are rejected.
"""
from __future__ import annotations

from pathlib import Path
import struct
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import das_dsk  # noqa: E402
import dsk_check  # noqa: E402
import verify_dsk  # noqa: E402

REC = 1024
NEXT = {1: 2, 2: 3, 3: 1}
PREV = {1: 3, 2: 1, 3: 2}


def make_das(bo, ints, dps, chars, layout, nresvr=1, ncomr=2, comment=b"synthetic comment"):
    """layout: list of directories, each a list of (type, nrec) clusters."""
    per = {1: 1024, 2: 128, 3: 256}
    pools = {}
    pools[3] = struct.pack(bo + f"{len(ints)}i", *ints)
    pools[2] = struct.pack(bo + f"{len(dps)}d", *dps)
    pools[1] = chars
    next_log = {1: 0, 2: 0, 3: 0}
    first_dir = 2 + nresvr + ncomr
    # compute directory record numbers
    dir_recs = []
    rec = first_dir
    for clusters in layout:
        dir_recs.append(rec)
        rec += 1 + sum(n for _, n in clusters)
    records = {}
    for di, clusters in enumerate(layout):
        d = dir_recs[di]
        words = [0] * 256
        words[0] = dir_recs[di - 1] if di > 0 else 0
        words[1] = dir_recs[di + 1] if di + 1 < len(layout) else 0
        lo_hi = {1: [0, 0], 2: [0, 0], 3: [0, 0]}
        phys = d + 1
        prev_t = None
        for ci, (t, n) in enumerate(clusters):
            if ci == 0:
                words[8] = t
                words[9] = n
            else:
                if t == NEXT[prev_t]:
                    words[9 + ci] = n
                elif t == PREV[prev_t]:
                    words[9 + ci] = -n
                else:
                    raise ValueError("adjacent clusters of the same type")
            prev_t = t
            for _ in range(n):
                k = next_log[t]
                size = 1 if t == 1 else (8 if t == 2 else 4)
                chunk = pools[t][k * REC:(k + 1) * REC]
                records[phys] = chunk.ljust(REC, b"\0")
                first_addr = k * per[t] + 1
                last_addr = (k + 1) * per[t]
                if lo_hi[t][0] == 0:
                    lo_hi[t][0] = first_addr
                lo_hi[t][1] = last_addr
                next_log[t] += 1
                phys += 1
                del size
        words[2:8] = lo_hi[1] + lo_hi[2] + lo_hi[3]
        records[d] = struct.pack(bo + "256i", *words)
    for t, pool in pools.items():
        if next_log[t] * REC < len(pool):
            raise ValueError(f"layout too small for type {t}")
    fmt = b"BIG-IEEE" if bo == ">" else b"LTL-IEEE"
    fr = bytearray(REC)
    fr[0:8] = b"DAS/DSK "
    fr[8:68] = b"synthetic.bds".ljust(60)
    fr[68:84] = struct.pack(bo + "4i", nresvr, 0, ncomr, len(comment))
    fr[84:92] = fmt
    out = bytearray(fr)
    out += b"\0" * (REC * nresvr)
    out += comment.ljust(REC * ncomr, b"\0")
    last = max(records)
    for r in range(first_dir, last + 1):
        out += records.get(r, b"\0" * REC)
    return bytes(out)


def synthetic_dsk(q):
    nv = 6 * (q + 1) ** 2
    np_ = 12 * q * q
    verts = []
    for i in range(nv):
        verts += [round(-123.45678 + 0.00731 * i, 5), round(54.321 - 0.00017 * i * i % 97, 5),
                  round(7.51237 + (i % 13) * 0.10013, 5)]
    plates = [(i % nv) + 1 for i in range(3 * np_)]
    xs, ys, zs = verts[0::3], verts[1::3], verts[2::3]
    bounds = [min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)]
    descr = [20101.0, 602.0, 1.0, 2.0, 10040.0, 1.0] + [0.0] * 10 + [-3.14, 3.14, -1.57, 1.57, 0.0, 300.0, -1e9, 1e9]
    dps = descr + bounds + [-1.0, -2.0, -3.0] + [0.5] + verts
    int_comp = [nv, np_, 64, 4, 4, 4, 2, 10, 20, 0] + plates + list(range(40))
    ibase = 11
    ints = [1_000_000, 4, 4, -1, -1, ibase, len(int_comp), 0, len(dps), 0, 0] + int_comp
    return ints, dps, verts, plates, bounds


def run():
    q = 4
    ints, dps, verts, plates, bounds = synthetic_dsk(q)
    n_int_rec = -(-len(ints) // 256)
    n_dp_rec = -(-len(dps) // 128)
    chars = b"x" * 1500  # two char records
    # split int and dp records across two directories with interleaving
    i1 = n_int_rec // 2
    d1 = n_dp_rec // 2
    layout = [
        [(3, i1), (1, 1), (2, d1), (3, 1)],                       # int, char(+), dp(+), int(+)
        [(2, n_dp_rec - d1), (1, 1), (3, n_int_rec - i1 - 1)],  # dp, char(-), int(-)
    ]
    assert n_int_rec - i1 - 1 > 0 and d1 > 0
    tmp = Path(tempfile.mkdtemp(prefix="dsk_selftest_"))
    try:
        for bo in (">", "<"):
            blob = make_das(bo, ints, dps, chars, layout)
            path = tmp / f"synthetic_{'be' if bo == '>' else 'le'}.bds"
            path.write_bytes(blob)
            src = das_dsk.FileSource(path)
            das, version, seg = das_dsk.open_single_dsk02(src)
            assert das.format == ("BIG-IEEE" if bo == ">" else "LTL-IEEE")
            assert len(das.directories) == 2, das.directories
            assert version == 1_000_000
            assert (seg.nv, seg.np) == (6 * (q + 1) ** 2, 12 * q * q)
            assert (seg.center_id, seg.surface_id, seg.frame_code, seg.data_class) == (602, 20101, 10040, 1)
            assert seg.vtxbds == bounds
            got_v = list(seg.vertices())
            assert got_v == verts, "vertex mismatch"
            assert list(seg.plates()) == plates, "plate mismatch"
            assert das.read_comments().startswith("synthetic comment")
            src.close()
            hdr, xs = verify_dsk.derive_x(blob)
            assert xs == verts[0::3], "verify reader X mismatch"
            assert hdr["nv"] == seg.nv and hdr["bounds"] == bounds and hdr["data_type"] == 2.0
            row = {"size_bytes": str(len(blob)), "q": str(q), "binary_format": das.format,
                   "center_id": "602", "surface_id": "20101", "frame_code": "10040", "data_class": "1"}
            seg2, v2, stats = dsk_check.full_check(row, path)
            assert list(v2) == verts and stats["axes"]["x"]["lattice5_within_2ulp_rate"] == 1.0
            # corruption: wrong pinned Q must be rejected
            bad = dict(row, q=str(q + 1))
            try:
                dsk_check.header_check(bad, path)
            except das_dsk.DasError:
                pass
            else:
                raise AssertionError("wrong Q accepted")
            # corruption: break a plate id
            broken_ints = list(ints)
            broken_ints[11 + 10] = seg.nv + 5
            bpath = tmp / "broken.bds"
            bpath.write_bytes(make_das(bo, broken_ints, dps, chars, layout))
            try:
                dsk_check.full_check(row, bpath)
            except das_dsk.DasError:
                pass
            else:
                raise AssertionError("out-of-range plate accepted")
            # corruption: float32-widened vertices must be rejected
            f32_dps = dps[:34] + [struct.unpack("f", struct.pack("f", v))[0] for v in verts]
            xs32 = f32_dps[34::3]; ys32 = f32_dps[35::3]; zs32 = f32_dps[36::3]
            f32_dps[24:30] = [min(xs32), max(xs32), min(ys32), max(ys32), min(zs32), max(zs32)]
            fpath = tmp / "f32.bds"
            fpath.write_bytes(make_das(bo, ints, f32_dps, chars, layout))
            try:
                dsk_check.full_check(row, fpath)
            except das_dsk.DasError:
                pass
            else:
                raise AssertionError("float32-widened vertices accepted")
    finally:
        for p in tmp.iterdir():
            p.unlink()
        tmp.rmdir()
    print("selftest ok: BIG-IEEE and LTL-IEEE synthetic DSK type-2 files, 2 directories, interleaved clusters")


if __name__ == "__main__":
    run()
