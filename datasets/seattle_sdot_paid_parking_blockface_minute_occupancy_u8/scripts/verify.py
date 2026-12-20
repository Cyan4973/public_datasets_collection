#!/usr/bin/env python3
"""Independent verification for seattle_sdot_paid_parking_blockface_minute_occupancy_u8.

Re-derives every sample from the local day files with a separate decoder
(zlib streaming + byte-level field split instead of gzip/csv), applies the same
missing-value policy (no rows -> no values, no padding; values must be decimal
integers 0..255) and drop rule, and requires byte-identical samples. Also
checks the index schema, manifest counts, pinned per-blockface totals, and
rejects constant, near-empty or duplicated samples.
"""
import hashlib
import json
import os
import sys
import tomllib
import zlib

DATASET_ID = "seattle_sdot_paid_parking_blockface_minute_occupancy_u8"
SERIES_ID = "paid_occupancy_u8"
HERE = os.path.dirname(os.path.abspath(__file__))
RECIPE = os.path.dirname(HERE)
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def gz_lines(path: str):
    dec = zlib.decompressobj(wbits=47)  # gzip or zlib header auto-detect
    tail = b""
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            data = tail + dec.decompress(chunk)
            lines = data.split(b"\n")
            tail = lines.pop()
            yield from lines
            while dec.unused_data:  # concatenated gzip members
                rest = dec.unused_data
                dec = zlib.decompressobj(wbits=47)
                data = tail + dec.decompress(rest)
                lines = data.split(b"\n")
                tail = lines.pop()
                yield from lines
    tail += dec.flush()
    if not dec.eof:
        fail(f"{path}: truncated compressed stream")
    for line in tail.split(b"\n"):
        if line:
            yield line


def month_days():
    lengths = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    for month, n in enumerate(lengths, start=1):
        for day in range(1, n + 1):
            yield f"2024-{month:02d}-{day:02d}"


def main() -> int:
    data_root = sys.argv[1]
    pinned = {}
    with open(os.path.join(HERE, "selected_blockfaces.tsv"), "rb") as handle:
        next(handle)
        for line in handle:
            f = line.split(b"\t")
            pinned[int(f[0])] = (int(f[1]), int(f[2]), int(f[3]))
    if len(pinned) != 630:
        fail(f"pinned selection has {len(pinned)} keys, expected 630")

    hashers = {k: hashlib.sha256() for k in pinned}
    counts = {k: [0] * 256 for k in pinned}
    last = {}
    days = list(month_days())
    if len(days) != 366:
        fail("calendar")
    for date in days:
        path = os.path.join(data_root, "downloads", DATASET_ID, "days", f"{date}.csv.gz")
        lines = gz_lines(path)
        if next(lines, None) != b'"sourceelementkey","occupancydatetime","paidoccupancy"':
            fail(f"{path}: header")
        chunk = {}
        prefix = b'"' + date.encode() + b"T"
        for line in lines:
            parts = line.split(b",")
            if len(parts) != 3:
                fail(f"{path}: record {line!r}")
            k_raw, t_raw, v_raw = (p.strip(b'"') for p in parts)
            key = int(k_raw)
            if key not in pinned:
                fail(f"{path}: key {key} not pinned")
            if not parts[1].startswith(prefix) or len(t_raw) != 23 or not t_raw.endswith(b":00.000"):
                fail(f"{path}: timestamp {t_raw!r}")
            hh, mm = int(t_raw[11:13]), int(t_raw[14:16])
            if hh > 23 or mm > 59:
                fail(f"{path}: clock {t_raw!r}")
            stamp = (date, hh * 60 + mm)
            if key in last and stamp <= last[key]:
                fail(f"{path}: key {key} not strictly increasing at {t_raw!r}")
            last[key] = stamp
            if not v_raw.isdigit() or len(v_raw) > 3 or (len(v_raw) > 1 and v_raw[:1] == b"0"):
                fail(f"{path}: value {v_raw!r}")
            v = int(v_raw)
            if v > 255:
                fail(f"{path}: value {v} > 255")
            chunk.setdefault(key, bytearray()).append(v)
            counts[key][v] += 1
        for key, buf in chunk.items():
            hashers[key].update(buf)

    expected = {}
    for key, (rows, mx, total) in sorted(pinned.items()):
        c = counts[key]
        n = sum(c)
        s = sum(i * x for i, x in enumerate(c))
        top = max(i for i, x in enumerate(c) if x) if n else -1
        if (n, s, top) != (rows, total, mx):
            fail(f"key {key}: rows/sum/max {(n, s, top)} != pinned {(rows, total, mx)}")
        nonzero = n - c[0]
        distinct = sum(1 for x in c if x)
        if nonzero >= 1000 and distinct >= 3:
            expected[f"samples/{DATASET_ID}/{SERIES_ID}/blockface_{key:06d}.bin"] = (hashers[key].hexdigest(), n, key)

    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle if line.strip()]
    if [r["sample_path"] for r in rows] != sorted(expected):
        fail("index sample set differs from the re-derived selection")
    seen_hashes = set()
    total_bytes = 0
    for r in rows:
        for field in REQUIRED:
            if field not in r:
                fail(f"index row missing {field}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"index typing wrong for {r['sample_path']}")
        digest, n, key = expected[r["sample_path"]]
        path = os.path.join(data_root, r["sample_path"])
        with open(path, "rb") as handle:
            data = handle.read()
        if len(data) != n or r["sample_size_bytes"] != n or r["value_count"] != n:
            fail(f"size mismatch {r['sample_path']}")
        got = hashlib.sha256(data).hexdigest()
        if got != digest or r.get("sha256") != digest:
            fail(f"content mismatch {r['sample_path']}")
        if r.get("sourceelementkey") != key or r.get("min_value") != min(data) or r.get("max_value") != max(data):
            fail(f"index metadata mismatch {r['sample_path']}")
        if min(data) == max(data):
            fail(f"constant sample {r['sample_path']}")
        if digest in seen_hashes:
            fail(f"duplicate sample content {r['sample_path']}")
        seen_hashes.add(digest)
        total_bytes += n

    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f"samples/{DATASET_ID}/{SERIES_ID}/{n}" for n in os.listdir(sample_dir))
    if on_disk != sorted(expected):
        fail("stray or missing files in the sample directory")

    lengths = sorted(r["value_count"] for r in rows)
    median = lengths[len(lengths) // 2]
    if len(rows) < 50 or median < 1000 or total_bytes > 1_000_000_000:
        fail(f"floor/cap: samples={len(rows)} median={median} bytes={total_bytes}")

    with open(os.path.join(RECIPE, "manifest.toml"), "rb") as handle:
        manifest = tomllib.load(handle)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series entry")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    print(f"verify ok: samples={len(rows)} total_bytes={total_bytes} median_values={median} "
          f"dropped={len(pinned) - len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
