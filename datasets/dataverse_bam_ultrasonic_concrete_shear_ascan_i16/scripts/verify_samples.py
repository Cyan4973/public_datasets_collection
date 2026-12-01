#!/usr/bin/env python3
"""Independent verification of the BAM shear-wave A-scan int16 samples.

Does not import us_npy.py. Re-reads every measured A-scan of every source NPY
by direct seek + struct.unpack, compares it value by value with the emitted
int16 sample, re-checks all padding vectors are zero, re-applies the same
dead-A-scan rule, and checks the index and manifest totals.
"""
import collections
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from array import array

NX, NY, NT = 201, 81, 4000
XR = range(7, 194)
YR = range(5, 76)
HDR_RE = re.compile(rb"\A\x93NUMPY\x01\x00\x76\x00\{'descr': '<f8', 'fortran_order': False, "
                    rb"'shape': \(201, 81, 4000\), \} *\n")
DATA_OFF = 128
MIN_DISTINCT = 64
MAX_MODE_FRAC = 0.5
SERIES = {
    "pk401_shear_rot00_ascan_codes_i16": ("pk401", "NI USB-6361"),
    "pk266_shear_rot00_ascan_codes_i16": ("pk266", "NI USB-6316"),
    "pk050_shear_rot00_ascan_codes_i16": ("pk050", "NI USB-6316"),
}
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def main(recipe_dir, data_root):
    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    dsid = manifest["dataset_id"]
    sources = {}
    with open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            r = dict(zip(head, line.rstrip("\n").split("\t")))
            if r["kind"] == "shear_rot00":
                sources[r["specimen"]] = r
    index_path = os.path.join(data_root, "index", dsid, "samples.jsonl")
    rows = [json.loads(line) for line in open(index_path, encoding="utf-8") if line.strip()]
    by_series = collections.defaultdict(list)
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail("index row lacks %s: %r" % (k, r.get("sample_path")))
        if r["dataset_id"] != dsid or r["series_id"] not in SERIES:
            fail("unexpected index row %r" % r["sample_path"])
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != ("int", 16, "little", 2):
            fail("bad type fields in %s" % r["sample_path"])
        by_series[r["series_id"]].append(r)
    if set(by_series) != set(SERIES):
        fail("series present %s" % sorted(by_series))

    digests = set()
    zero_vec = bytes(NT * 8)
    zero_slab = bytes(NY * NT * 8)
    grand_values = 0
    for sid, (spec, daq) in SERIES.items():
        srows = sorted(by_series[sid], key=lambda r: r["y_index"])
        if [r["y_index"] for r in srows] != list(YR):
            fail("%s: y lines %r" % (sid, [r["y_index"] for r in srows]))
        src = sources[spec]
        npy = os.path.join(data_root, "downloads", dsid, spec, src["filename"])
        if os.path.getsize(npy) != int(src["size"]):
            fail("%s size" % npy)
        rails = 0
        values = 0
        lo, hi = 32767, -32768
        with open(npy, "rb") as fh:
            if not HDR_RE.match(fh.read(DATA_OFF)):
                fail("%s: NPY header is not v1 '<f8' C-order (201, 81, 4000) with 128-byte header" % npy)
            # padding: whole X slabs outside XR, and Y vectors outside YR inside XR
            for ix in range(NX):
                if ix not in XR:
                    fh.seek(DATA_OFF + ix * NY * NT * 8)
                    if fh.read(NY * NT * 8) != zero_slab:
                        fail("%s: padded X slab %d not zero" % (spec, ix))
                else:
                    for iy in range(NY):
                        if iy not in YR:
                            fh.seek(DATA_OFF + (ix * NY + iy) * NT * 8)
                            if fh.read(NT * 8) != zero_vec:
                                fail("%s: padded vector (%d, %d) not zero" % (spec, ix, iy))
            for r in srows:
                iy = r["y_index"]
                if r["specimen"] != spec or r["daq"] != daq or r["source_file_id"] != int(src["file_id"]):
                    fail("%s: provenance fields of %s" % (sid, r["sample_path"]))
                if r["y_mm"] != 10 * iy or r["ascan_count"] != len(XR) or r["samples_per_ascan"] != NT:
                    fail("%s: geometry fields of %s" % (sid, r["sample_path"]))
                path = os.path.join(data_root, r["sample_path"])
                raw = open(path, "rb").read()
                n = len(XR) * NT
                if len(raw) != 2 * n or r["sample_size_bytes"] != 2 * n or r["value_count"] != n:
                    fail("%s: size %d" % (path, len(raw)))
                dig = hashlib.sha256(raw).hexdigest()
                if dig != r["sha256"] or dig in digests:
                    fail("%s: sha256 mismatch or duplicate sample" % path)
                digests.add(dig)
                codes = struct.unpack("<%dh" % n, raw)
                for k, ix in enumerate(XR):
                    fh.seek(DATA_OFF + (ix * NY + iy) * NT * 8)
                    src_vals = struct.unpack("<%dd" % NT, fh.read(NT * 8))
                    seg = codes[k * NT:(k + 1) * NT]
                    if src_vals != tuple(map(float, seg)):
                        bad = next(t for t in range(NT) if src_vals[t] != float(seg[t]))
                        fail("%s: x=%d y=%d t=%d source %r != code %d" % (spec, ix, iy, bad, src_vals[bad], seg[bad]))
                    cnt = collections.Counter(seg)
                    if len(cnt) < MIN_DISTINCT or cnt.most_common(1)[0][1] > MAX_MODE_FRAC * NT:
                        fail("%s: degenerate A-scan x=%d y=%d" % (spec, ix, iy))
                smin, smax = min(codes), max(codes)
                if (smin, smax) != (r["min"], r["max"]) or smin == smax:
                    fail("%s: min/max" % path)
                lo, hi = min(lo, smin), max(hi, smax)
                rails += codes.count(32767) + codes.count(-32768)
                values += n
        mser = [s for s in manifest["series"] if s["id"] == sid]
        if len(mser) != 1:
            fail("manifest series %s" % sid)
        m = mser[0]
        if m["sample_count"] != len(srows) or m["total_size_bytes"] != 2 * values:
            fail("%s: manifest sample_count/total_size_bytes %d/%d != realized %d/%d"
                 % (sid, m["sample_count"], m["total_size_bytes"], len(srows), 2 * values))
        if (m["role"], m["numeric_kind"], m["bit_width"], m["endianness"]) != ("primary", "int", 16, "little"):
            fail("%s: manifest type fields" % sid)
        grand_values += values
        print("verify ok %s samples=%d values=%d min=%d max=%d rail_hits=%d" % (sid, len(srows), values, lo, hi, rails))
    if len(rows) != sum(len(v) for v in by_series.values()):
        fail("row count")
    print("verify_summary samples=%d values=%d bytes=%d" % (len(rows), grand_values, 2 * grand_values))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        fail("usage: verify_samples.py <recipe_dir> <data_root>")
    main(sys.argv[1], sys.argv[2])
