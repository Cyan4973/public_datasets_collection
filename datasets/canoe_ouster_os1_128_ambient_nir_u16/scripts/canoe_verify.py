#!/usr/bin/env python3
"""Independent verifier for the CANOE Ouster OS1-128 ambient recipe.

Re-derives every sample from the downloaded .bin scans by unpacking full
'<dddHQHH' records (pycanoe's numpy dtype; not the byte slicing used by
canoe_build.py), re-checks the staggered beam-major layout from the record
timestamps, re-applies the same deterministic degenerate-scan rule,
byte-compares each sample, recomputes every index field and statistic, checks
the sample directory against the index, and checks the manifest counts.

Usage: canoe_verify.py DATA_ROOT MANIFEST_TOML
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import canoe_common as cc  # noqa: E402  (constants and pin list only)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def rederive(buf: bytes, name_ts: int, label: str) -> tuple[bytes, list[int]]:
    if len(buf) != 131072 * 38 or struct.calcsize("<dddHQHH") != 38:
        fail(f"{label} size {len(buf)}")
    recs = list(struct.iter_unpack("<dddHQHH", buf))
    ts = [r[4] for r in recs]
    amb = [r[6] for r in recs]
    cols = ts[:1024]
    if sorted(set(cols)) != cols:
        fail(f"{label} row-0 timestamps not strictly increasing")
    if not 95_000 <= cols[-1] - cols[0] <= 105_000:
        fail(f"{label} revolution span {cols[-1] - cols[0]} us")
    if cols[511] != name_ts:
        fail(f"{label} column 511 timestamp {cols[511]} != file name {name_ts}")
    for k in range(131072):
        if ts[k] != cols[k % 1024]:
            fail(f"{label} point {k} timestamp breaks the staggered beam-major layout")
    payload = struct.pack("<131072H", *amb)
    return payload, amb


def stats(vals: list[int]) -> dict:
    tally = Counter(vals)
    n = len(vals)
    top = max(tally.values())
    mode = min(v for v, c in tally.items() if c == top)
    return {
        "min": min(tally), "max": max(tally),
        "mean": round(sum(vals) / n, 4),
        "distinct_values": len(tally), "modal_value": mode,
        "modal_fraction": round(top / n, 6),
        "zero_fraction": round(tally.get(0, 0) / n, 6),
        "saturated_fraction": round(tally.get(65535, 0) / n, 6),
    }


def main() -> None:
    data_root = Path(sys.argv[1])
    manifest = tomllib.loads(Path(sys.argv[2]).read_text())
    pins = cc.load_pins()
    dl = data_root / "downloads" / cc.DATASET_ID
    sdir = data_root / "samples" / cc.DATASET_ID / cc.SERIES_ID
    index_path = data_root / "index" / cc.DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")

    expected_paths = []
    skipped = 0
    digests = set()
    for k, pin in enumerate(pins):
        f = dl / pin["sequence"] / f"{pin['timestamp_us']}.bin"
        buf = f.read_bytes()
        if len(buf) != pin["size_bytes"] or hashlib.md5(buf).hexdigest() != pin["md5"]:
            fail(f"{f} size/MD5 mismatch with pins")
        payload, amb = rederive(buf, pin["timestamp_us"], pin["key"])
        st = stats(amb)
        if st["distinct_values"] < cc.MIN_DISTINCT or st["modal_fraction"] > cc.MAX_MODAL_FRACTION:
            skipped += 1
            continue
        rel = f"samples/{cc.DATASET_ID}/{cc.SERIES_ID}/{pin['sequence']}_{pin['timestamp_us']}.u16"
        expected_paths.append(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"index lacks {rel}")
        on_disk = (data_root / rel).read_bytes()
        if on_disk != payload:
            fail(f"{rel} differs from independent re-derivation")
        dig = hashlib.sha256(payload).hexdigest()
        if dig in digests:
            fail(f"{rel} duplicate payload")
        digests.add(dig)
        want = {
            "dataset_id": cc.DATASET_ID, "series_id": cc.SERIES_ID, "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": 262144, "value_count": 131072, "sample_shape": [128, 1024],
            "sequence": pin["sequence"], "source_key": pin["key"], "source_md5": pin["md5"],
            "source_sha256": hashlib.sha256(buf).hexdigest(),
            "timestamp_us": pin["timestamp_us"], "sha256": dig, **st,
        }
        for key, val in want.items():
            if row.get(key) != val:
                fail(f"{rel} index field {key}={row.get(key)!r}, re-derived {val!r}")
        if st["min"] == st["max"]:
            fail(f"{rel} constant")
        if (k + 1) % 50 == 0:
            print(f"verified {k + 1}/{len(pins)}")

    if skipped > cc.MAX_SKIP_FRACTION * len(pins):
        fail(f"{skipped} degenerate scans")
    if sorted(expected_paths) != sorted(by_path):
        fail("index rows differ from the re-derived sample set")
    on_disk = sorted(p.name for p in sdir.iterdir())
    if on_disk != sorted(Path(p).name for p in expected_paths):
        fail("sample directory contents differ from the index")
    total = sum(r["sample_size_bytes"] for r in index)
    seqs = {r["sequence"] for r in index}
    if len(seqs) != cc.PINNED_SEQUENCES:
        fail(f"only {len(seqs)} sequences realised")

    series = [s for s in manifest["series"] if s["id"] == cc.SERIES_ID]
    if len(series) != 1:
        fail("manifest series entry missing")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realised {len(index)}/{total}")
    if s["role"] != "primary" or s["numeric_kind"] != "uint" or s["bit_width"] != 16:
        fail("manifest series typing mismatch")
    print(f"verify ok samples={len(index)} skipped={skipped} bytes={total} sequences={len(seqs)}")


if __name__ == "__main__":
    main()
