#!/usr/bin/env python3
"""Independent verification of the LAGEOS-1 CRD time-of-flight samples.

Re-derives every sample from the local .frd.gz files with a separate decode
path (zlib.decompressobj on raw bytes, byte-level record split, struct
packing) and byte-compares it with the emitted sample.  Also checks the index,
the manifest totals, the acceptance floors, the value range and degeneracy.
Same missing-value policy as build: every record 10 is kept regardless of its
filter flag, and any non-numeric/non-finite/out-of-range time of flight is
fatal.  Pure standard library.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "ilrs_edc_lageos1_fullrate_slr_time_of_flight_f64"
SERIES_ID = "lageos1_fullrate_two_way_time_of_flight_f64"
TOF_MIN = 0.035
TOF_MAX = 0.070
YEAR = "2021"  # must agree with scripts/crd.py
DAILY_RE = re.compile(rf"lageos1_{YEAR}\d{{4}}\.frd\.gz")
# mislabelled CHAL pass (TOF 0.13 s) -- see EXCLUDED in scripts/crd.py
EXCLUDED = {"lageos1_20210912.frd.gz"}


def gunzip_members(blob: bytes) -> bytes:
    out = []
    while blob:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out.append(d.decompress(blob))
        out.append(d.flush())
        if not d.eof:
            raise SystemExit("truncated gzip stream")
        blob = d.unused_data.lstrip(b"\x00")
    return b"".join(out)


def rederive(path: Path) -> tuple[bytes, int, float, float]:
    text = gunzip_members(path.read_bytes())
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines or not re.match(rb"^\s*[Hh]1\s+[Cc][Rr][Dd]\s", lines[0]):
        raise SystemExit(f"{path.name}: does not start with an H1 CRD header")
    vals = []
    for ln in lines:
        parts = ln.split()
        head = parts[0].lower()
        if head == b"h3" and (
            len(parts) < 5 or parts[1].lower() != b"lageos1"
            or not all(t.isdigit() for t in parts[2:5])
            or (int(parts[2]), int(parts[3]), int(parts[4])) != (7603901, 1155, 8820)
        ):
            raise SystemExit(f"{path.name}: non-LAGEOS-1 target record {ln[:60]!r}")
        if head == b"h4" and (
            len(parts) < 22 or not parts[1].isdigit() or int(parts[1]) != 0
            or not parts[20].isdigit() or int(parts[20]) != 2
        ):
            raise SystemExit(f"{path.name}: H4 not full-rate two-way {ln[:80]!r}")
        if head == b"10":
            v = float(parts[2].decode("ascii"))
            if not math.isfinite(v) or v < TOF_MIN or v > TOF_MAX:
                raise SystemExit(f"{path.name}: time of flight out of range {parts[2]!r}")
            vals.append(v)
    if not vals:
        raise SystemExit(f"{path.name}: no record-10 ranges")
    return struct.pack(f"<{len(vals)}d", *vals), len(vals), min(vals), max(vals)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    files_dir = Path(args.downloads) / "files"

    sources = []
    with open(args.sources, encoding="utf-8") as handle:
        handle.readline()
        for line in handle:
            if line.strip():
                name, size, *_ = line.rstrip("\n").split("\t")
                if not DAILY_RE.fullmatch(name):
                    raise SystemExit(f"sources.tsv row is not a {YEAR} daily file: {name}")
                if name in EXCLUDED:
                    raise SystemExit(f"sources.tsv pins excluded file {name}")
                sources.append((name, int(size)))

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(sources):
        raise SystemExit(f"index rows {len(rows)} != pinned files {len(sources)}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    expected_names = sorted(n[: -len(".frd.gz")] + ".bin" for n, _ in sources)
    if on_disk != expected_names:
        raise SystemExit("sample directory does not contain exactly one .bin per pinned file")

    counts = []
    total_bytes = 0
    for (name, size), row in zip(sources, rows):
        src = files_dir / name
        if src.stat().st_size != size:
            raise SystemExit(f"{name}: local size mismatch")
        stem = name[: -len(".frd.gz")]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin"
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "float_format": "ieee754", "source_file": name,
        }
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"{name}: index field {k}={row.get(k)!r} expected {v!r}")
        payload, n, lo, hi = rederive(src)
        actual = (data_root / rel).read_bytes()
        if actual != payload:
            raise SystemExit(f"{name}: sample bytes differ from independent re-derivation")
        if row["value_count"] != n or row["sample_size_bytes"] != len(actual) or len(actual) != 8 * n:
            raise SystemExit(f"{name}: index counts disagree with sample")
        if row["min"] != lo or row["max"] != hi:
            raise SystemExit(f"{name}: index min/max disagree")
        if n < 2 or lo == hi:
            raise SystemExit(f"{name}: degenerate (constant or single-value) sample")
        distinct = len(set(struct.unpack(f"<{n}d", actual)))
        if distinct < max(2, n // 100):
            raise SystemExit(f"{name}: only {distinct} distinct values in {n}")
        counts.append(n)
        total_bytes += len(actual)

    counts.sort()
    m = len(counts)
    median = counts[m // 2] if m % 2 else (counts[m // 2 - 1] + counts[m // 2]) / 2
    total_values = sum(counts)
    if not (total_values >= 10_000 or total_bytes >= 100_000) or median < 1000:
        raise SystemExit(f"floor failure: values={total_values} bytes={total_bytes} median={median}")
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest lacks the primary series")
    s = series[0]
    if s["sample_count"] != m or s["total_size_bytes"] != total_bytes:
        raise SystemExit(
            f"manifest totals stale: manifest=({s['sample_count']}, {s['total_size_bytes']}) "
            f"realized=({m}, {total_bytes})"
        )
    print(
        f"verify=ok samples={m} values={total_values} bytes={total_bytes} "
        f"median_values={median} min_values={counts[0]} max_values={counts[-1]}"
    )


if __name__ == "__main__":
    sys.exit(main())
