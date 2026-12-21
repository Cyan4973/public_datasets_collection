#!/usr/bin/env python3
"""Independently re-derive and check the studyforrest pupil-area uint16 output.

Independent of build_pupil.py: streams each pinned .tsv.gz through
zlib.decompressobj, decodes text, parses column 3 with float() and requires an
exact integer in 0..65535 (same fatal policy as build), re-applies the
zero-fraction >= 0.80 tracking-failure exclusion, then byte-compares every
sample, checks the index rows, the manifest sample_count / total_size_bytes,
the acceptance floors and rejects constant or degenerate series.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True

DATASET_ID = "openneuro_ds000113_studyforrest_eyelink_pupil_area_u16"
SERIES_ID = "eyelink_pupil_area_u16"
ZERO_LIMIT = 0.80
REQUIRED_INDEX = {
    "dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
    "element_size_bytes", "sample_size_bytes", "value_count",
}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def md5_sha(path: Path) -> tuple[str, str]:
    m, s = hashlib.md5(), hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            m.update(chunk)
            s.update(chunk)
    return m.hexdigest(), s.hexdigest()


def gunzip_stream(path: Path) -> str:
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    parts = []
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            parts.append(d.decompress(chunk))
    parts.append(d.flush())
    if not d.eof or d.unused_data:
        fail(f"{path.name}: gzip stream incomplete or trailing data")
    return b"".join(parts).decode("ascii")


def pupil_values(text: str, label: str) -> list[int]:
    out = []
    rows = text.split("\n")
    if rows and rows[-1] == "":
        rows.pop()
    for i, line in enumerate(rows):
        cols = line.split("\t")
        if len(cols) != 4:
            fail(f"{label}: row {i} has {len(cols)} columns")
        try:
            f = float(cols[2])
        except ValueError:
            fail(f"{label}: row {i} pupil {cols[2]!r} not numeric")
        if not (f == f) or f in (float("inf"), float("-inf")) or f != int(f):
            fail(f"{label}: row {i} pupil {cols[2]!r} is not an exact integer")
        v = int(f)
        if v < 0 or v > 65535:
            fail(f"{label}: row {i} pupil {v} outside uint16")
        out.append(v)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    args = ap.parse_args()
    root = args.data_root.resolve()
    dl = root / "downloads" / DATASET_ID
    series_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads((args.recipe_dir / "manifest.toml").read_text(encoding="utf-8"))

    pins = [ln.split("\t") for ln in (args.recipe_dir / "runs.tsv").read_text(encoding="utf-8").splitlines()[1:] if ln]
    if len(pins) != 120:
        fail(f"runs.tsv has {len(pins)} rows")
    index = [json.loads(ln) for ln in index_path.read_text(encoding="utf-8").splitlines() if ln]
    by_path = {}
    for row in index:
        missing = REQUIRED_INDEX - set(row)
        if missing:
            fail(f"index row lacks {sorted(missing)}")
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            fail(f"index row ids wrong: {row['sample_path']}")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 16, "little", 2):
            fail(f"index row type wrong: {row['sample_path']}")
        if row["sample_path"] in by_path:
            fail(f"duplicate index path {row['sample_path']}")
        by_path[row["sample_path"]] = row

    expected_paths = set()
    kept_counts = []
    excluded = 0
    for subject, run, key, size, etag, _ in pins:
        name = key.rsplit("/", 1)[1]
        src = dl / "runs" / name
        if src.stat().st_size != int(size):
            fail(f"{name}: size differs from pin")
        md5, sha = md5_sha(src)
        if md5 != etag:
            fail(f"{name}: md5 differs from pinned ETag")
        values = pupil_values(gunzip_stream(src), name)
        n = len(values)
        zeros = sum(1 for v in values if v == 0)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{subject}_ses-movie_task-movie_run-{run}_pupil_area.bin"
        if zeros / n >= ZERO_LIMIT:
            excluded += 1
            if (root / rel).exists() or rel in by_path:
                fail(f"{name}: tracking-failure run (zero fraction {zeros / n:.4f}) was emitted")
            continue
        expected_paths.add(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"{name}: kept run missing from index")
        payload = struct.pack(f"<{n}H", *values)
        actual = (root / rel).read_bytes()
        if actual != payload:
            fail(f"{rel}: bytes differ from independent re-derivation")
        if row["value_count"] != n or row["sample_size_bytes"] != 2 * n:
            fail(f"{rel}: index value_count/sample_size_bytes wrong")
        if row.get("source_sha256") != sha or row.get("sample_sha256") != hashlib.sha256(payload).hexdigest():
            fail(f"{rel}: index checksums wrong")
        lo, hi = min(values), max(values)
        if row.get("min") != lo or row.get("max") != hi or row.get("zero_count") != zeros:
            fail(f"{rel}: index min/max/zero_count wrong")
        if abs(row.get("zero_fraction", -1) - round(zeros / n, 6)) > 1e-9:
            fail(f"{rel}: index zero_fraction wrong")
        distinct = len(set(values))
        transitions = sum(1 for a, b in zip(values, values[1:]) if a != b)
        if lo == hi or distinct < 50 or transitions < 0.01 * n or n < 1000:
            fail(f"{rel}: constant or degenerate (distinct={distinct} transitions={transitions} n={n})")
        if sum(1 for v in values if v) == 0:
            fail(f"{rel}: no valid pupil samples")
        kept_counts.append(n)
        print(f"ok {rel} n={n} zero_fraction={zeros / n:.4f} range={lo}..{hi} distinct={distinct}")

    if set(by_path) != expected_paths:
        fail(f"index paths differ from re-derived kept set: extra={sorted(set(by_path) - expected_paths)[:3]}")
    on_disk = {str(p.relative_to(root)) for p in series_dir.glob("*.bin")}
    if on_disk != expected_paths:
        fail(f"sample files differ from kept set: extra={sorted(on_disk - expected_paths)[:3]}")
    other = [p for p in (root / "samples" / DATASET_ID).rglob("*.bin") if p.parent != series_dir]
    if other:
        fail(f"unexpected sample files outside the series dir: {other[:3]}")

    total_values = sum(kept_counts)
    total_bytes = 2 * total_values
    if total_values < 10_000 or statistics.median(kept_counts) < 1000:
        fail("acceptance floor not met")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one series with the series id")
    s = series[0]
    if s.get("role") != "primary" or s.get("numeric_kind") != "uint" or s.get("bit_width") != 16:
        fail("manifest series role/type wrong")
    if s.get("sample_count") != len(kept_counts) or s.get("total_size_bytes") != total_bytes:
        fail(
            f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
            f"!= realized {len(kept_counts)}/{total_bytes}"
        )
    print(
        f"verify ok: kept={len(kept_counts)} excluded={excluded} values={total_values} bytes={total_bytes} "
        f"median_values={statistics.median(kept_counts)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
