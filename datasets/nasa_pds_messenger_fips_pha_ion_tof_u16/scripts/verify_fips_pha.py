#!/usr/bin/env python3
"""Independent verifier for nasa_pds_messenger_fips_pha_ion_tof_u16.

Re-derives every sample with a different decoder than build (strided byte
slices of the 38-byte rows instead of struct.iter_unpack), byte-compares it
with the emitted sample, re-checks MD5s, labels, the missing-value policy
(TIME_OF_FLIGHT must be <= 2047; the 9999 NA sentinel is fatal), the index
fields, the sample listing and the manifest totals, and rejects degenerate
samples.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import tomllib

DATASET_ID = "nasa_pds_messenger_fips_pha_ion_tof_u16"
SERIES_ID = "fips_pha_time_of_flight_u16"
ROW = 38
OFF = 22
MIN_DISTINCT = 50
MAX_TOP_FRACTION = 0.80


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 22)
            if not b:
                return h.hexdigest()
            h.update(b)


def label_value(text, key):
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*\"?([^\"\r\n]*?)\"?\s*$", text, re.M)
    return m.group(1).strip() if m else None


def rederive(data):
    """Return little-endian uint16 bytes of TIME_OF_FLIGHT, failing on any value > 2047."""
    n = len(data) // ROW
    if n * ROW != len(data):
        fail("partial row")
    b0 = data[OFF::ROW]
    b1 = data[OFF + 1::ROW]
    b2 = data[OFF + 2::ROW]
    b3 = data[OFF + 3::ROW]
    if len(b3) != n:
        fail("stride decode length")
    if b0.count(0) != n or b1.count(0) != n:
        fail("TIME_OF_FLIGHT >= 65536 present")
    if max(b2) > 7:
        fail("TIME_OF_FLIGHT > 2047 present (9999 NA sentinel or out of 11-bit range)")
    out = bytearray(2 * n)
    out[0::2] = b3
    out[1::2] = b2
    return bytes(out), b2, b3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    manifest = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    sources = list(csv.DictReader(open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8"), delimiter="\t"))
    index = [json.loads(l) for l in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8")]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")

    fmt = open(os.path.join(dl, "FIPS_PHA.FMT"), encoding="latin-1").read()
    m = re.search(r"NAME\s*=\s*TIME_OF_FLIGHT\s+COLUMN_NUMBER\s*=\s*7\s+BYTES\s*=\s*4\s+"
                  r"DATA_TYPE\s*=\s*MSB_UNSIGNED_INTEGER\s+START_BYTE\s*=\s*23\s", fmt)
    if not m:
        fail("FIPS_PHA.FMT TIME_OF_FLIGHT definition changed")

    seen_hashes = {}
    total_values = total_bytes = 0
    counts = []
    global_hist = {}
    for s in sources:
        dat = os.path.join(dl, os.path.basename(s["dat_url"]))
        lbl = os.path.join(dl, os.path.basename(s["lbl_url"]))
        for p, k in ((dat, "dat"), (lbl, "lbl")):
            if os.path.getsize(p) != int(s[k + "_bytes"]):
                fail(f"size {p}")
            if md5(p) != s[k + "_md5"]:
                fail(f"md5 {p}")
        lt = open(lbl, encoding="latin-1").read()
        rows = int(s["rows"])
        if int(label_value(lt, "FILE_RECORDS")) != rows or int(label_value(lt, "ROWS")) != rows \
                or int(label_value(lt, "ROW_BYTES")) != ROW or int(label_value(lt, "RECORD_BYTES")) != ROW:
            fail(f"label rows/bytes {lbl}")
        if not (label_value(lt, "MISSION_PHASE_NAME") or "").startswith("MERCURY ORBIT"):
            fail(f"phase {lbl}")
        if label_value(lt, "^STRUCTURE") != "FIPS_PHA.FMT":
            fail(f"structure {lbl}")
        data = open(dat, "rb").read()
        if len(data) != rows * ROW:
            fail(f"ROWS*38 != size for {dat}")
        expect, b2, b3 = rederive(data)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{os.path.basename(dat)[:-4]}.bin"
        row = by_path.pop(rel, None)
        if row is None:
            fail(f"no index row for {rel} (build drops nothing at these sizes)")
        got = open(os.path.join(root, rel), "rb").read()
        if got != expect:
            fail(f"sample bytes differ from re-derivation: {rel}")
        n = rows
        hist = {}
        for hi, lo in zip(b2, b3):
            v = hi << 8 | lo
            hist[v] = hist.get(v, 0) + 1
        top = max(hist.values()) / n
        if len(hist) < MIN_DISTINCT or top > MAX_TOP_FRACTION:
            fail(f"degenerate sample {rel}: distinct={len(hist)} top={top:.3f}")
        for v, c in hist.items():
            global_hist[v] = global_hist.get(v, 0) + c
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * n, "value_count": n,
            "min": min(hist), "max": max(hist), "distinct_values": len(hist),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"index {k}={row.get(k)!r} expected {v!r} for {rel}")
        h = hashlib.sha256(got).hexdigest()
        if h in seen_hashes:
            fail(f"duplicate samples {rel} {seen_hashes[h]}")
        seen_hashes[h] = rel
        total_values += n
        total_bytes += 2 * n
        counts.append(n)
    if by_path:
        fail(f"index rows without source: {sorted(by_path)[:3]}")
    on_disk = sorted(f for f in os.listdir(sample_dir))
    if len(on_disk) != len(sources) or any(not f.endswith(".bin") for f in on_disk):
        fail("sample directory listing does not match sources")

    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest series entry missing")
    if series[0]["sample_count"] != len(counts) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals: samples={len(counts)} bytes={total_bytes}")
    counts.sort()
    median = counts[len(counts) // 2]
    if total_values < 10000 or median < 1000:
        fail("below acceptance floor")
    gt255 = sum(c for v, c in global_hist.items() if v > 255) / total_values
    print(f"verify=ok samples={len(counts)} values={total_values} bytes={total_bytes} median_values={median} "
          f"min={min(global_hist)} max={max(global_hist)} distinct={len(global_hist)} fraction_gt_255={gt255:.4f}")


if __name__ == "__main__":
    main()
