#!/usr/bin/env python3
"""Synthetic self-test: writes a small CDF v3 file with the same layout as the
REACH L1C daily files (global ADRs up front, zVDRs Epoch -> sensor_ids ->
dosimeter_flavors -> dose_rate, their VXR/VVRs, then dose_rate's attribute
entries, then the next variable 'lat' whose VDR begins the part that
download.sh does not fetch), truncates it at the dose_rate VDRnext pointer,
and checks that reachcdf/reach.py (build) and verify_samples.py (independent
sequential scan) agree with the generated ground truth: values bit-exact,
UTC-day cut, missing-value policy and skip reasons. Planted violations: a
flipped sample bit, a file whose UDL_Source is not PROVISIONAL, and an
emitted value off the 6-significant-digit lattice must each make both build
and the verifier fail.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import reach  # noqa: E402
from reachcdf import CDFPrefix  # noqa: E402

DATE = "20240101"
SENSORS = [(101, "X", "W"), (102, "Y", "V"), (105, "Y", "U"), (169, "X", "Z"),
           (114, "X", "W"), (116, "Y", "V"), (133, "X", "W")]


class W:
    def __init__(self):
        self.buf = bytearray(struct.pack(">II", 0xCDF30001, 0x0000FFFF))

    def rec(self, rtype: int, body: bytes) -> int:
        off = len(self.buf)
        self.buf += struct.pack(">qi", 12 + len(body), rtype) + body
        return off

    def patch_q(self, off: int, value: int) -> None:
        struct.pack_into(">q", self.buf, off, value)


def vdr_body(dtype, maxrec, nelems, num, name, dims, flags=3):
    b = struct.pack(">qiiqqii", 0, dtype, maxrec, 0, 0, flags, 0) + b"\0" * 12
    b += struct.pack(">iiqi", nelems, num, -1, 1) + name.encode().ljust(256, b"\0")
    b += struct.pack(">i", len(dims)) + b"".join(struct.pack(">i", d) for d in dims)
    b += b"".join(struct.pack(">i", -1) for _ in dims)
    return b


def vxr_body(first, last, leaf):
    return struct.pack(">qii", 0, 1, 1) + struct.pack(">i", first) + struct.pack(">i", last) + struct.pack(">q", leaf)


def adr_body(num, scope, gr_head, ngr, az_head, naz, name):
    return (struct.pack(">qqiiiiiqiii", 0, gr_head, scope, num, ngr, ngr - 1, 0, az_head, naz, naz - 1, 0)
            + name.encode().ljust(256, b"\0"))


def aedr_body(attr, dtype, num, nelems, value: bytes):
    return struct.pack(">qiiii", 0, attr, dtype, num, nelems) + struct.pack(">iiiii", 0, 0, 0, 0, 0) + value


def make_values(nrec: int, rng: random.Random):
    """Ground-truth dose_rate[nrec][ns][2] with piecewise-constant runs and
    planted missing values; returns (values, expected skip reasons)."""
    ns = len(SENSORS)
    vals = [[[0.0, 0.0] for _ in range(ns)] for _ in range(nrec)]
    for s in range(ns):
        for slot in range(2):
            cur = 0.0
            for r in range(nrec):
                if rng.random() < 0.15:
                    cur = float("%.5e" % (10 ** rng.uniform(-8, -3))) if rng.random() > 0.05 else 0.0
                vals[r][s][slot] = cur
    nan = float("nan")
    for r in range(0, nrec, 997):          # sensor 101: scattered fill on both slots (kept)
        vals[r][0] = [reach.FILL, reach.FILL]
    for r in range(0, nrec, 1500):         # sensor 102: scattered NaN (kept)
        vals[r][1] = [nan, nan]
    for r in range(0, nrec // 6):          # sensor 114: ~17% NaN -> skipped
        vals[r][4] = [nan, nan]
    for r in range(nrec):                  # sensor 116: all NaN -> skipped
        vals[r][5] = [nan, nan]
    for r in range(nrec):                  # sensor 133 DOSE2: 90% zeros -> skipped; DOSE1 kept
        if r % 10:
            vals[r][6][1] = 0.0
    vals[nrec - 1][3] = [float("inf"), 1.0]  # boundary record (next midnight): must be cut
    expected = {(114, 0): "missing_fraction_gt_0.10", (114, 1): "missing_fraction_gt_0.10",
                (116, 0): "all_missing", (133, 1): "one_value_share_gt_0.80"}
    return vals, expected


def write_file(nrec: int, vals, udl: str = "PROVISIONAL") -> tuple[bytes, int]:
    ns = len(SENSORS)
    w = W()
    cdr = w.rec(1, struct.pack(">qiiiiiiiii", 0, 3, 9, 6, 3, 0, 0, 0, -1, -1) + b"\0" * 256)
    gdr = w.rec(2, struct.pack(">qqqqiiiiiqiii", 0, 0, 0, 0, 0, 0, -1, 0, 5, 0, 0, -1, -1))
    w.patch_q(cdr + 12, gdr)
    gattrs = [("Logical_file_id", f"reach_all_l1c_prelim_{DATE}T000000_v1.0.0"),
              ("Logical_source", "reach_all_prelim"), ("Data_version", "1.0.0"),
              ("Data_type", "prelim>Preliminary"), ("Data_level", "L1C>Level 1 C"),
              ("Mission_group", "REACH"), ("Time_resolution", "5 seconds"), ("UDL_Source", udl),
              ("Rules_of_use", "See Usage Guidelines at: https://zenodo.org/record/6423507#.x")]
    vattr_names = ["FILLVAL", "UNITS", "DEPEND_0", "DEPEND_1", "DEPEND_2", "FIELDNAM", "LATONLY"]
    adrs = []
    for i, (n, v) in enumerate(gattrs):
        e = w.rec(5, aedr_body(i, 51, 0, len(v), v.encode()))
        adrs.append(w.rec(4, adr_body(i, 1, e, 1, 0, 0, n)))
    # zVDRs
    labels = []
    for sid, a, b in SENSORS:
        labels += [f"DOSE1 (Flavor {a}) in rad/second", f"DOSE2 (Flavor {b}) in rad/second"]
    specs = [("Epoch", 33, nrec - 1, 1, []), ("sensor_ids", 4, 0, 1, [ns]),
             ("dosimeter_flavors", 51, 0, 32, [ns, 2]), ("dose_rate", 45, nrec - 1, 1, [ns, 2])]
    vdrs = []
    for num, (name, dt_, mr, ne, dims) in enumerate(specs):
        vdrs.append(w.rec(8, vdr_body(dt_, mr, ne, num, name, dims, 3 if mr else 2)))
    for x, y in zip(vdrs, vdrs[1:]):
        w.patch_q(x + 12, y)
    struct.pack_into(">q", w.buf, gdr + 12 + 8, vdrs[0])
    start, _end = reach.day_bounds_tt2000(DATE)
    payloads = [
        struct.pack(f"<{nrec}q", *[start + 5_000_000_000 * r for r in range(nrec)]),
        struct.pack(f"<{ns}i", *[s[0] for s in SENSORS]),
        b"".join(lbl.encode().ljust(32, b"\0") for lbl in labels),
        b"".join(struct.pack("<d", vals[r][s][k]) for r in range(nrec) for s in range(ns) for k in range(2)),
    ]
    for (name, dt_, mr, ne, dims), vdr, pay in zip(specs, vdrs, payloads):
        vxr = w.rec(6, vxr_body(0, mr, 0))
        leaf = w.rec(7, pay)
        struct.pack_into(">q", w.buf, vxr + 12 + 16 + 8, leaf)
        struct.pack_into(">q", w.buf, vdr + 12 + 16, vxr)
        struct.pack_into(">q", w.buf, vdr + 12 + 24, vxr)
    # dose_rate attribute entries + ADRs right after the dose_rate VVR
    vals_attr = [(45, 1, struct.pack("<d", reach.FILL)), (51, 11, b"0.01 J / kg"), (51, 5, b"Epoch"),
                 (51, 10, b"sensor_ids"), (51, 20, b"dosimeter_flavor_ids"), (51, 9, b"dose_rate")]
    az_first = {}
    base = len(gattrs)
    for i, (dt_, ne, raw) in enumerate(vals_attr):
        e = w.rec(9, aedr_body(base + i, dt_, 3, ne, raw))
        az_first[i] = e
        adrs.append(w.rec(4, adr_body(base + i, 2, 0, 0, e, 2, vattr_names[i])))
    range_end = len(w.buf)
    # next variable 'lat' (beyond the prefix) and its own attribute bits
    lat = w.rec(8, vdr_body(45, nrec - 1, 1, 4, "lat", [ns]))
    w.patch_q(vdrs[-1] + 12, lat)
    e_lat = w.rec(9, aedr_body(base, 45, 4, 1, struct.pack("<d", reach.FILL)))
    w.patch_q(az_first[0] + 12, e_lat)  # FILLVAL entry chain continues beyond the prefix
    e_only = w.rec(9, aedr_body(base + 6, 51, 4, 3, b"deg"))
    adrs.append(w.rec(4, adr_body(base + 6, 2, 0, 0, e_only, 1, vattr_names[6])))
    for x, y in zip(adrs, adrs[1:]):
        w.patch_q(x + 12, y)
    lat_vxr = w.rec(6, vxr_body(0, nrec - 1, 0))
    lat_vvr = w.rec(7, b"\0" * (nrec * ns * 8))
    struct.pack_into(">q", w.buf, lat_vxr + 12 + 16 + 8, lat_vvr)
    struct.pack_into(">q", w.buf, lat + 12 + 16, lat_vxr)
    struct.pack_into(">q", w.buf, gdr + 12 + 16, adrs[0])
    struct.pack_into(">q", w.buf, gdr + 12 + 24, len(w.buf))
    struct.pack_into(">i", w.buf, gdr + 12 + 36, len(adrs))
    return bytes(w.buf), range_end


def main() -> None:
    rng = random.Random(20261220)
    nrec = 17281
    vals, expected = make_values(nrec, rng)
    full, range_end = write_file(nrec, vals)
    prefix = full[:range_end]
    ns = len(SENSORS)
    c = CDFPrefix(prefix, len(full))
    dr = c.zvars["dose_rate"]
    assert c.vdr_beyond == range_end and c.attr_entries_beyond == 1 and c.adr_beyond > 0, \
        (c.vdr_beyond, c.attr_entries_beyond, c.adr_beyond)
    assert c.var_attrs["dose_rate"]["FILLVAL"] == [reach.FILL]
    (_f, _l, vvr, rs), = c.leaves("dose_rate")
    nxt = struct.unpack(">q", prefix[dr.offset + 12:dr.offset + 20])[0]
    assert nxt == range_end
    raw = c.read_raw("dose_rate")
    exp_raw = b"".join(struct.pack("<d", vals[r][s][k]) for r in range(nrec) for s in range(ns) for k in range(2))
    assert raw == exp_raw, "reachcdf dose_rate decode mismatch"
    sensors = ",".join(f"{sid}:{a}{b}" for sid, a, b in SENSORS)
    row = {"date": DATE, "key": f"x/{DATE[:4]}/reach_all_l1c_prelim_{DATE}t000000_v1.0.0.cdf",
           "size": str(len(full)), "etag": "0" * 32, "range_end": str(range_end),
           "dose_rate_records": str(nrec), "vvr_offset": str(vvr), "sensors": sensors}
    row["udl_source"] = "PROVISIONAL"
    tmp = tempfile.mkdtemp(prefix="reach_selftest_")
    try:
        rdir, droot, idx, stats = fixture(os.path.join(tmp, "good"), prefix, row)
        got_skips = {(s["sensor_id"], int(s["slot"][-1]) - 1): s["reason"] for s in stats["skips"]}
        assert got_skips == expected, got_skips
        n_excl = sum(1 for _sid, _a, b in SENSORS if b in reach.EXCLUDED_FLAVORS)
        assert stats["excluded_sibling_flavor_columns"] == {"V": 2, "U": 1}, stats["excluded_sibling_flavor_columns"]
        assert len(idx) == 2 * ns - n_excl - len(expected)
        assert all(r["flavor"] in reach.FLAVORS for r in idx)
        for r in idx:
            s = [x[0] for x in SENSORS].index(r["sensor_id"])
            k = int(r["dosimeter_slot"][-1]) - 1
            want = [vals[i][s][k] for i in range(nrec - 1)]  # last record = next midnight, cut
            want = [v for v in want if v == v and v != reach.FILL and abs(v) != float("inf")]
            data = open(os.path.join(droot, r["sample_path"]), "rb").read()
            assert data == struct.pack(f"<{len(want)}d", *want), r["sample_path"]
            assert r["day_records"] == nrec - 1 and r["value_count"] == len(want)
        rc, err = run_verify(rdir, droot)
        assert rc == 0, err
        # violation 1: one flipped bit in a sample must fail the verifier
        p = os.path.join(droot, idx[0]["sample_path"])
        b = bytearray(open(p, "rb").read())
        b[100] ^= 1
        open(p, "wb").write(b)
        rc, err = run_verify(rdir, droot)
        assert rc != 0 and "differ" in err, "verifier accepted a tampered sample"
        # violation 2: UDL_Source not PROVISIONAL (same length, so every offset is unchanged)
        full2, end2 = write_file(nrec, vals, udl="QUICKLOOK__")
        assert end2 == range_end and len(full2) == len(full)
        prefix2 = full2[:end2]
        for pinned in ("PROVISIONAL", "QUICKLOOK__"):
            expect_fail(lambda: fixture(os.path.join(tmp, "udl_" + pinned), prefix2, dict(row, udl_source=pinned)),
                        "UDL_Source")
        reach.REQUIRED_UDL_SOURCE = "QUICKLOOK__"  # build a consistent fixture the verifier must reject
        try:
            rdir2, droot2, _i, _s = fixture(os.path.join(tmp, "udl_fx"), prefix2, dict(row, udl_source="QUICKLOOK__"))
        finally:
            reach.REQUIRED_UDL_SOURCE = "PROVISIONAL"
        rc, err = run_verify(rdir2, droot2)
        assert rc != 0 and "UDL_Source" in err, ("verifier accepted a non-PROVISIONAL file", err)
        # violation 3: an emitted value off the 6-significant-digit lattice (sensor 101 DOSE1, kept)
        vals3 = [[list(x) for x in rec] for rec in vals]
        vals3[10][0][0] = 1.2345678e-05
        full3, end3 = write_file(nrec, vals3)
        prefix3 = full3[:end3]
        expect_fail(lambda: fixture(os.path.join(tmp, "lat"), prefix3, row), "6-significant-digit")
        reach.CHECK_LATTICE = False  # consistent fixture the verifier must reject
        try:
            rdir3, droot3, _i, _s = fixture(os.path.join(tmp, "lat_fx"), prefix3, row)
        finally:
            reach.CHECK_LATTICE = True
        rc, err = run_verify(rdir3, droot3)
        assert rc != 0 and "6-significant-digit" in err, ("verifier accepted an off-lattice value", err)
    finally:
        shutil.rmtree(tmp)
    print(f"selftest ok: synthetic prefix {range_end} of {len(full)} bytes, {len(idx)} samples, "
          f"{len(expected)} expected skips, 3 planted violations rejected")


def fixture(base: str, prefix: bytes, row: dict):
    """Recipe dir + data root holding one prefix; runs reach.build and writes a
    manifest with the realized totals. Returns (rdir, droot, index, stats)."""
    rdir, droot = os.path.join(base, "recipe"), os.path.join(base, "data")
    dl = os.path.join(droot, "downloads", reach.DATASET_ID, "cdf")
    os.makedirs(rdir)
    os.makedirs(dl)
    with open(os.path.join(rdir, "sources.tsv"), "w") as fh:
        fh.write("\t".join(reach.SOURCES_HEADER) + "\n" + "\t".join(row[k] for k in reach.SOURCES_HEADER) + "\n")
    with open(os.path.join(dl, os.path.basename(row["key"]) + ".prefix"), "wb") as fh:
        fh.write(prefix)
    reach.build(rdir, droot)
    idx = [json.loads(x) for x in open(os.path.join(droot, "index", reach.DATASET_ID, "samples.jsonl"))]
    stats = json.load(open(os.path.join(droot, "filtered", reach.DATASET_ID, "ingest_stats.json")))
    totals = {}
    for r in idx:
        t = totals.setdefault(r["series_id"], [0, 0])
        t[0] += 1
        t[1] += r["sample_size_bytes"]
    with open(os.path.join(rdir, "manifest.toml"), "w") as fh:
        for sid in reach.SERIES.values():
            cnt, size = totals.get(sid, [0, 0])
            fh.write(f'[[series]]\nid = "{sid}"\nsample_count = {cnt}\ntotal_size_bytes = {size}\n\n')
    return rdir, droot, idx, stats


def run_verify(rdir: str, droot: str) -> tuple[int, str]:
    r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "verify_samples.py"), "--recipe-dir", rdir,
                        "--data-root", droot, "--min-samples", "1"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE, text=True)
    return r.returncode, r.stderr


def expect_fail(fn, needle: str) -> None:
    try:
        fn()
    except reach.RecipeError as exc:
        assert needle in str(exc), (needle, str(exc))
        return
    raise AssertionError(f"build accepted a planted violation ({needle})")

if __name__ == "__main__":
    main()
