#!/usr/bin/env python3
"""Independent verification of the WIC K0 int16 frames.

Re-decodes every pinned CDF with the rVariable reader, re-applies the
eligibility rule and the even-spacing pick written out below (not imported
from wic_k0.py), and checks every sample byte-for-byte, the index rows, the
degeneracy guards, the repository floors and the manifest totals.
"""

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdf26r import CDF  # noqa: E402

DATASET_ID = "spdf_image_fuv_wic_k0_auroral_raw_pixels_i16"
SERIES_ID = "wic_pixels_i16"
PER_DAY = 160
NPIX = 65536


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def expected_records(c, day):
    """Independent re-implementation of the eligibility rule and pick."""
    pix = c.rvars["WIC_PIXELS"]
    nrec = pix.max_rec + 1
    # Frame offsets straight from the VVR blocks.
    offs = []
    for first, last, off in c.iter_blocks("WIC_PIXELS"):
        offs.extend(off + (r - first) * NPIX * 2 for r in range(first, last + 1))
    if len(offs) != nrec:
        fail("offset count")
    ep = c.read_values("EPOCH")
    q = c.read_values("DATA_QUAL")
    hv = c.read_values("HV_MCP")
    day0 = (dt.date(int(day[:4]), int(day[4:6]), int(day[6:])).toordinal() + 365) * 86400000.0
    day1 = day0 + 86400000.0
    elig = []
    prev = -1.0
    for i in range(nrec):
        if not (hv[i] >= 1000.0 and q[i] == 1 and day0 <= ep[i] < day1 and ep[i] > prev):
            continue
        a = struct.unpack_from(">65536h", c.data, offs[i])
        if min(a) < 0:
            continue
        bad_row = False
        for r in range(256):
            row = a[r * 256:(r + 1) * 256]
            if max(row) == 0:
                bad_row = True
                break
        if bad_row or len(set(a)) < 256:
            continue
        elig.append(i)
        prev = ep[i]
    m = len(elig)
    if m > PER_DAY:
        elig = [elig[(j * m) // PER_DAY] for j in range(PER_DAY)]
    return [(i, offs[i], ep[i]) for i in elig]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = os.path.join(args.repo_root, args.data_dir)
    src_dir = os.path.join(root, "downloads", DATASET_ID, "cdf")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")

    with open(idx_path) as f:
        rows = [json.loads(line) for line in f if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")

    srcs = []
    with open(args.sources) as f:
        f.readline()
        for line in f:
            if line.strip():
                k, fn, size, etag, lm = line.rstrip("\n").split("\t")
                srcs.append((k, fn, int(size)))

    expected_paths = []
    hashes = set()
    total_values = 0
    per_day = {}
    for key, fn, size in srcs:
        p = os.path.join(src_dir, fn)
        if os.path.getsize(p) != size:
            fail(f"source size {fn}")
        with open(p, "rb") as f:
            data = f.read()
        c = CDF(data)
        if c.rvars["WIC_PIXELS"].data_type != 2 or c.r_dim_sizes != (256, 256):
            fail(f"{fn}: WIC_PIXELS not CDF_INT2 256x256")
        day = fn.split("_")[3]
        recs = expected_records(c, day)
        if len(recs) < PER_DAY // 2:
            fail(f"{fn}: only {len(recs)} frames")
        per_day[day] = len(recs)
        for i, off, ep in recs:
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/im_k0_wic_{day}_r{i:04d}.i16"
            expected_paths.append(rel)
            r = by_path.get(rel)
            if r is None:
                fail(f"missing index row {rel}")
            with open(os.path.join(root, rel), "rb") as f:
                got = f.read()
            be = data[off:off + NPIX * 2]
            want = struct.pack("<65536h", *struct.unpack(">65536h", be))
            if got != want:
                fail(f"sample bytes differ {rel}")
            a = struct.unpack("<65536h", got)
            lo, hi = min(a), max(a)
            if lo < 0:
                fail(f"negative value in {rel}")
            distinct = len(set(a))
            if distinct < 256 or hi - lo < 256:
                fail(f"degenerate frame {rel}")
            modal = collections.Counter(a).most_common(1)[0][1]
            if modal > NPIX // 2:
                fail(f"modal value covers more than half of {rel}")
            h = hashlib.sha256(got).hexdigest()
            if h in hashes:
                fail(f"duplicate frame content {rel}")
            hashes.add(h)
            exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                   "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                   "sample_size_bytes": NPIX * 2, "value_count": NPIX, "min": lo, "max": hi,
                   "sha256": h, "source_record": i, "epoch_cdf_ms": ep, "source_key": key}
            for k, v in exp.items():
                if r.get(k) != v:
                    fail(f"index field {k} for {rel}: {r.get(k)!r} != {v!r}")
            total_values += NPIX
    if sorted(expected_paths) != sorted(by_path):
        fail("index rows do not match the re-derived selection")
    on_disk = sorted(f for f in os.listdir(sample_dir))
    if on_disk != sorted(os.path.basename(p) for p in expected_paths):
        fail("stray or missing files in sample directory")

    n = len(expected_paths)
    total_bytes = n * NPIX * 2
    if total_values < 10000 and total_bytes < 100000:
        fail("below aggregate floor")
    if NPIX < 1000:
        fail("median sample below floor")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")

    with open(args.manifest, "rb") as f:
        man = tomllib.load(f)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != n or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {n}/{total_bytes}")
    print(f"verify ok samples={n} bytes={total_bytes} days={len(per_day)} per_day={json.dumps(per_day, sort_keys=True)}")


if __name__ == "__main__":
    main()
