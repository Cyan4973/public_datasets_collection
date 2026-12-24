#!/usr/bin/env python3
"""Independent re-derivation of every sample.

Decoding path differs from the builder: the truncated gzip ranges are inflated
with gzip.GzipFile.read1() (stopping at the truncation EOFError), the unit
string is pulled out with a byte regex and converted with bytes.split/int, and
samples are read back with struct.  Same selection policy: complete lines only,
exact HuBERT frame count (num_samples-400)//320+1 and |n-50*duration|<=2,
>=100 distinct units, first occurrence of a cut id wins, any unit >=500 fatal.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import struct
import sys

DATASET_ID = "hf_yfyeung_librilight_hubert_l9_km500_unit_ids_u16"
SERIES_ID = "hubert_l9_km500_unit_ids_u16"
RANGE_BYTES = 3145728
KMEANS_RE = re.compile(rb'"kmeans":\s*"([0-9 ]*)"')
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
            "endianness", "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def gunzip_prefix(raw: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as g:
        while True:
            try:
                chunk = g.read1(1 << 16)
            except EOFError:
                break
            if not chunk:
                break
            buf.write(chunk)
    return buf.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dl", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--ranges", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--expect-count", type=int, required=True)
    ap.add_argument("--expect-bytes", type=int, required=True)
    a = ap.parse_args()

    index = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    by_path = {}
    for row in index:
        for k in REQUIRED:
            if k not in row:
                fail(f"index row lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "uint", 16, "little", 2):
            fail(f"bad dtype fields in {row['sample_path']}")
        if row["sample_path"] in by_path:
            fail(f"duplicate index path {row['sample_path']}")
        by_path[row["sample_path"]] = row

    expected = {}
    seen_ids: set[str] = set()
    for line in open(a.ranges, encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        tag, rel, _size, _oid, pre, rng = line.rstrip("\n").split("\t")
        split = tag.split("_")[0]
        raw = open(os.path.join(a.dl, "ranges", f"{tag}.jsonl.gz.r0-{RANGE_BYTES - 1}"), "rb").read()
        if len(raw) != RANGE_BYTES or hashlib.sha256(raw[:65536]).hexdigest() != pre:
            fail(f"{tag}: range length or prefix hash mismatch")
        if rng != "-" and hashlib.sha256(raw).hexdigest() != rng:
            fail(f"{tag}: range SHA-256 mismatch")
        text = gunzip_prefix(raw)
        lines = text.split(b"\n")[:-1]        # last element is partial (or empty)
        for li, ln in enumerate(lines):
            meta = json.loads(ln)
            cid = meta["id"]
            if meta["type"] != "MonoCut" or not cid.startswith(split + "/"):
                fail(f"{tag}:{li} bad record")
            m = KMEANS_RE.search(ln)
            if not m:
                fail(f"{tag}:{li} no kmeans field")
            vals = [int(t) for t in m.group(1).split()]
            if vals and max(vals) >= 500:
                fail(f"{tag}:{li} unit >= 500")
            ns = int(meta["recording"]["num_samples"])
            dur = float(meta["duration"])
            n = len(vals)
            if cid in seen_ids:
                continue
            if n != (ns - 400) // 320 + 1 or abs(n - 50.0 * dur) > 2.0:
                continue
            if len(set(vals)) < 100:
                continue
            seen_ids.add(cid)
            expected[f"samples/{DATASET_ID}/{SERIES_ID}/{tag}/{li:04d}.bin"] = (cid, vals)

    if set(expected) != set(by_path):
        fail(f"index/re-derivation mismatch: missing={len(set(expected) - set(by_path))} "
             f"extra={len(set(by_path) - set(expected))}")

    series_dir = os.path.join(a.data_root, "samples", DATASET_ID)
    on_disk = set()
    for root, _dirs, files in os.walk(series_dir):
        for f in files:
            on_disk.add(os.path.relpath(os.path.join(root, f), a.data_root))
    if on_disk != set(expected):
        fail(f"stray or missing sample files: {len(on_disk ^ set(expected))}")

    total = 0
    hashes = set()
    for path, (cid, vals) in expected.items():
        row = by_path[path]
        data = open(os.path.join(a.data_root, path), "rb").read()
        n = len(data) // 2
        if len(data) != 2 * len(vals) or row["sample_size_bytes"] != len(data) or row["value_count"] != n:
            fail(f"{path}: size mismatch")
        stored = struct.unpack(f"<{n}H", data)
        if list(stored) != vals:
            fail(f"{path}: content mismatch")
        if row.get("cut_id") != cid or row.get("min") != min(stored) or row.get("max") != max(stored):
            fail(f"{path}: index metadata mismatch")
        if row.get("distinct_units") != len(set(stored)) or len(set(stored)) < 100:
            fail(f"{path}: degenerate or distinct-count mismatch")
        h = hashlib.sha256(data).hexdigest()
        if row.get("sha256") != h:
            fail(f"{path}: sha256 mismatch")
        if h in hashes:
            fail(f"{path}: duplicate sample content")
        hashes.add(h)
        total += len(data)

    vc = sorted(by_path[p]["value_count"] for p in expected)
    median = vc[len(vc) // 2]
    if median < 1000:
        fail(f"median value count {median} < 1000")
    if len(expected) != a.expect_count or total != a.expect_bytes:
        fail(f"manifest mismatch: realized count={len(expected)} bytes={total}, "
             f"manifest count={a.expect_count} bytes={a.expect_bytes}")
    print(f"verify ok samples={len(expected)} bytes={total} values={total // 2} "
          f"median_values={median} speakers={len({c.split('/')[1] for c, _ in expected.values()})}")


if __name__ == "__main__":
    sys.exit(main())
