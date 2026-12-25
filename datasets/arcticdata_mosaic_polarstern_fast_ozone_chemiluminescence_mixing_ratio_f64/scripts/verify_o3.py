#!/usr/bin/env python3
"""Independent verification for the MOSAiC Polarstern 10 Hz o3 recipe.

Re-decodes every pinned o3 block with array('d') + byteswap (build uses
struct), re-applies the missing-value policy (drop exactly -99999.0 and NaN,
keep order, skip hours under 90% valid), and checks the samples byte for
byte, the index fields and statistics, degeneracy, width honesty and the
manifest totals.
"""
import argparse
import array
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from o3_header import check_o3_header  # noqa: E402

N_TIME = 36000
FILL = -99999.0
MIN_VALID = 32400  # 90% of 36000
PLAUSIBLE = (-5.0, 150.0)  # ppb; values outside are counted, > 1% per hour is fatal
SERIES_ID = "o3_10hz_f64"
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "float_format",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg):
    raise SystemExit("VERIFY FAILED: " + msg)


def be_doubles(raw):
    a = array.array("d")
    if a.itemsize != 8:
        fail("platform double is not 8 bytes")
    a.frombytes(raw)
    if sys.byteorder == "little":
        a.byteswap()
    return a


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--recipe", required=True)
    p.add_argument("--data-dir", required=True)
    p.add_argument("--dataset-id", required=True)
    a = p.parse_args()
    dl = os.path.join(a.data_dir, "downloads", a.dataset_id)

    with open(os.path.join(a.recipe, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("expected exactly one primary series %s" % SERIES_ID)
    ser = prim[0]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("float", 64, "little"):
        fail("manifest series type mismatch")

    hours = []
    with open(os.path.join(a.recipe, "hours.tsv"), encoding="utf-8") as f:
        next(f)
        for line in f:
            if line.strip():
                n, size, hl, begin, sha = line.rstrip("\n").split("\t")
                hours.append((n, int(size), int(hl), int(begin), sha))

    expected = []  # (stem, file_name, bytes, kept, n_fill, n_nan, o3_sha)
    months = set()
    for name, size, hl, begin, pinned_sha in hours:
        s = name.split("_MOSAiC_")[0]
        head = open(os.path.join(dl, "hours", s + ".head"), "rb").read()
        h, v = check_o3_header(head, name)
        if (h["header_len"], v["begin"]) != (hl, begin):
            fail("%s header_len/o3_begin mismatch" % name)
        raw = open(os.path.join(dl, "hours", s + ".o3"), "rb").read()
        if len(raw) != 8 * N_TIME:
            fail("%s o3 block size %d" % (name, len(raw)))
        o3_sha = hashlib.sha256(raw).hexdigest()
        if pinned_sha != "-" and o3_sha != pinned_sha:
            fail("%s o3 sha256 mismatch" % name)
        vals = be_doubles(raw)
        n_fill = sum(1 for x in vals if x == FILL)
        n_nan = sum(1 for x in vals if math.isnan(x))
        if any(math.isinf(x) for x in vals):
            fail("%s infinite values" % name)
        kept = array.array("d", (x for x in vals if not (x == FILL or math.isnan(x))))
        if len(kept) < MIN_VALID:
            print("expected skip %s valid=%d" % (name, len(kept)))
            continue
        out = array.array("d", kept)
        if sys.byteorder != "little":
            out.byteswap()
        expected.append((s, name, out.tobytes(), kept, n_fill, n_nan, o3_sha))
        months.add(name[:7])

    idx_path = os.path.join(a.data_dir, "index", a.dataset_id, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    if len(rows) != len(expected):
        fail("index has %d rows, expected %d" % (len(rows), len(expected)))
    sample_dir = os.path.join(a.data_dir, "samples", a.dataset_id, SERIES_ID)
    on_disk = sorted(x for x in os.listdir(sample_dir))
    if on_disk != sorted(e[0] + ".bin" for e in expected):
        fail("sample directory contents do not match the expected hours")

    digests = set()
    total_bytes = total_values = 0
    f32_exact_total = 0
    steps = []
    for row, (s, name, payload, kept, n_fill, n_nan, o3_sha) in zip(rows, expected):
        missing = INDEX_KEYS - row.keys()
        if missing:
            fail("index row lacks %s" % sorted(missing))
        rel = os.path.join("samples", a.dataset_id, SERIES_ID, s + ".bin")
        want = {"dataset_id": a.dataset_id, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "float",
                "bit_width": 64, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(payload), "value_count": len(kept), "source_file": name,
                "source_o3_sha256": o3_sha, "fill_count": n_fill, "nan_count": n_nan}
        for k, val in want.items():
            if row.get(k) != val:
                fail("%s index %s=%r expected %r" % (name, k, row.get(k), val))
        got = open(os.path.join(a.data_dir, rel), "rb").read()
        if got != payload:
            fail("%s sample bytes differ from independent decode" % name)
        dig = hashlib.sha256(got).hexdigest()
        if row.get("sample_sha256") != dig or dig in digests:
            fail("%s sample digest mismatch or duplicate" % name)
        digests.add(dig)
        lo, hi = min(kept), max(kept)
        if row.get("min") != lo or row.get("max") != hi:
            fail("%s min/max mismatch" % name)
        distinct = sorted(set(kept))
        if row.get("distinct_count") != len(distinct):
            fail("%s distinct_count mismatch" % name)
        n = len(kept)
        mean = sum(kept) / n
        std = math.sqrt(sum((x - mean) ** 2 for x in kept) / n)
        if abs(row.get("mean", 0.0) - mean) > 1e-9 * max(1.0, abs(mean)):
            fail("%s mean mismatch" % name)
        if len(distinct) < 50 or std <= 0.003:
            fail("%s degenerate: distinct=%d std=%.5f" % (name, len(distinct), std))
        outside = sum(1 for x in kept if not (PLAUSIBLE[0] <= x <= PLAUSIBLE[1]))
        if outside > 0.01 * n:
            fail("%s %d values outside plausible ozone range %r" % (name, outside, PLAUSIBLE))
        f32_exact_total += sum(1 for x in kept if struct.unpack("<f", struct.pack("<f", x))[0] == x)
        diffs = [b - c for c, b in zip(distinct, distinct[1:])]
        steps.append(min(diffs))
        total_bytes += len(got)
        total_values += n

    if f32_exact_total > 0.05 * total_values:
        fail("%.2f%% of values are float32-exact: float64 width not justified" % (100.0 * f32_exact_total / total_values))
    if len(months) < 10:
        fail("only %d campaign months covered" % len(months))
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d != realized %d/%d" % (
            ser["sample_count"], ser["total_size_bytes"], len(rows), total_bytes))
    values = sorted(r["value_count"] for r in rows)
    median = values[len(values) // 2]
    if total_values < 10000 or median < 1000:
        fail("below floor")
    steps.sort()
    print("verify_ok samples=%d values=%d bytes=%d months=%d median_values=%d f32_exact=%d "
          "lattice_step_min/median/max=%.7f/%.7f/%.7f" % (
              len(rows), total_values, total_bytes, len(months), median, f32_exact_total,
              steps[0], steps[len(steps) // 2], steps[-1]))


if __name__ == "__main__":
    main()
