#!/usr/bin/env python3
"""Independent verification of the Rfam 15.2 E-value float64 samples.

Re-derives every sample from Rfam.full_region.gz with a separate parser
(bytes-level split, struct packing, incremental hashing so the 5.3M-row
tRNA family is never held in memory), and checks the stored files, the
sample index, the selection rule and the manifest totals.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import struct
import tomllib
from pathlib import Path

DATASET_ID = "ebi_rfam152_full_region_cmsearch_hit_evalue_f64"
MIN_HITS = 1000
EXPECTED_HEADER = (b"rfam_acc\trfamseq_acc\tseq_start\tseq_end\tbit_score\t"
                   b"evalue_score\tcm_start\tcm_end\ttruncated\ttype\n")
INDEX_KEYS = {
    "dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
    "endianness", "element_size_bytes", "sample_size_bytes", "value_count",
}
ALLOWED_EVALUE_CHARS = set(b"0123456789.eE+-")
BATCH = 65536


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def check_sample_file(path: Path, row: dict) -> set[float]:
    """Stream a stored sample; return up to a few distinct values."""
    size = path.stat().st_size
    if size != row["sample_size_bytes"] or size != 8 * row["value_count"]:
        fail(f"{path}: size {size} disagrees with index")
    sha = hashlib.sha256()
    lo, hi = math.inf, -math.inf
    distinct: set[float] = set()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(8 * BATCH)
            if not chunk:
                break
            sha.update(chunk)
            vals = struct.unpack(f"<{len(chunk) // 8}d", chunk)
            for v in vals:
                if not math.isfinite(v) or v < 0.0:
                    fail(f"{path}: stored value {v!r} is not a finite non-negative E-value")
            lo = min(lo, min(vals))
            hi = max(hi, max(vals))
            if len(distinct) < 3:
                distinct.update(vals)
    if sha.hexdigest() != row["sha256"]:
        fail(f"{path}: sha256 mismatch with index")
    if len(distinct) < 2:
        fail(f"{path}: sample is constant (degenerate)")
    if lo != row["min"] or hi != row["max"]:
        fail(f"{path}: min/max {lo!r}/{hi!r} != index {row['min']!r}/{row['max']!r}")
    if lo == hi:
        fail(f"{path}: constant sample")
    return distinct


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--full-region", type=Path, required=True)
    ap.add_argument("--family", type=Path, required=True)
    ap.add_argument("--index", type=Path, required=True)
    ap.add_argument("--stats", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()
    data_root = args.data_root.resolve()

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id mismatch")
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primaries) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly one (primary) series")
    series = primaries[0]
    if (series["numeric_kind"], series["bit_width"], series["endianness"]) != ("float", 64, "little"):
        fail("manifest series must be little-endian float64")
    series_dir = (data_root / series["output_path"]).resolve()

    # --- index and stored files ---------------------------------------------
    rows: dict[str, dict] = {}
    with args.index.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            row = json.loads(line)
            missing = INDEX_KEYS - row.keys()
            if missing:
                fail(f"index line {n}: missing {sorted(missing)}")
            if row["dataset_id"] != DATASET_ID or row["series_id"] != series["id"]:
                fail(f"index line {n}: wrong dataset/series id")
            if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("float", 64, "little", 8):
                fail(f"index line {n}: wrong numeric description")
            if row.get("float_format", "ieee754") != "ieee754":
                fail(f"index line {n}: float_format must be ieee754")
            acc = row["rfam_acc"]
            if acc in rows:
                fail(f"index line {n}: duplicate family {acc}")
            path = (data_root / row["sample_path"]).resolve()
            if path.parent != series_dir or path.name != f"{acc}.bin":
                fail(f"index line {n}: unexpected sample path {row['sample_path']}")
            rows[acc] = row
    on_disk = {p.name for p in series_dir.iterdir()}
    if on_disk != {f"{a}.bin" for a in rows}:
        fail(f"sample directory and index disagree: extra={sorted(on_disk - {f'{a}.bin' for a in rows})[:5]}")

    distinct_all: set[float] = set()
    for acc, row in rows.items():
        distinct_all |= check_sample_file((data_root / row["sample_path"]), row)
    if len(distinct_all) < 2:
        fail("series is degenerate across samples")
    print(f"stored_files_ok samples={len(rows)}")

    # --- family table ---------------------------------------------------------
    num_full: dict[str, int] = {}
    with gzip.open(args.family, "rb") as fh:
        for raw in fh:
            cols = raw.rstrip(b"\n").split(b"\t")
            num_full[cols[0].decode("ascii")] = int(cols[15])

    # --- independent re-derivation from the source ---------------------------
    done: set[str] = set()
    matched = 0
    total_rows = 0
    zero_kept = 0

    def finish(acc: str, count: int, full: int, sha: "hashlib._Hash") -> None:
        nonlocal matched
        if full != num_full.get(acc, -1):
            fail(f"family {acc}: {full} full rows vs family.txt num_full={num_full.get(acc)}")
        row = rows.get(acc)
        if count >= MIN_HITS:
            if row is None:
                fail(f"family {acc} has {count} rows but no sample")
            if row["value_count"] != count or row["sha256"] != sha.hexdigest():
                fail(f"family {acc}: re-derived bytes differ from stored sample")
            matched += 1
        elif row is not None:
            fail(f"family {acc} has only {count} rows but was emitted")

    with gzip.open(args.full_region, "rb") as fh:
        if fh.readline() != EXPECTED_HEADER:
            fail("source header mismatch")
        cur = None
        count = full = 0
        sha = hashlib.sha256()
        batch: list[float] = []
        for raw in fh:
            fields = raw.split(b"\t")
            if len(fields) != 10 or not raw.endswith(b"\n"):
                fail(f"malformed source row {raw[:80]!r}")
            acc = fields[0].decode("ascii")
            if acc != cur:
                if cur is not None:
                    if batch:
                        sha.update(struct.pack(f"<{len(batch)}d", *batch))
                        batch = []
                    finish(cur, count, full, sha)
                    done.add(cur)
                if acc in done:
                    fail(f"family {acc} is not contiguous in the source")
                cur, count, full, sha = acc, 0, 0, hashlib.sha256()
            token = fields[5]
            if not token or not set(token) <= ALLOWED_EVALUE_CHARS:
                fail(f"family {acc}: bad evalue token {token!r}")
            try:
                v = float(token)
            except ValueError:
                fail(f"family {acc}: unparsable evalue token {token!r}")
            if not math.isfinite(v) or v < 0.0:
                fail(f"family {acc}: non-finite or negative evalue {token!r}")
            if v == 0.0:
                zero_kept += 1
            kind = fields[9].rstrip(b"\n")
            if kind == b"full":
                full += 1
            elif kind != b"seed":
                fail(f"family {acc}: unexpected type {kind!r}")
            batch.append(v)
            if len(batch) >= BATCH:
                sha.update(struct.pack(f"<{len(batch)}d", *batch))
                batch = []
            count += 1
            total_rows += 1
        if cur is None:
            fail("source has no rows")
        if batch:
            sha.update(struct.pack(f"<{len(batch)}d", *batch))
        finish(cur, count, full, sha)
        done.add(cur)

    if matched != len(rows):
        fail(f"only {matched} of {len(rows)} indexed families were re-derived")
    missing_fams = [a for a, n in num_full.items() if n > 0 and a not in done]
    if missing_fams:
        fail(f"families with num_full>0 absent from source: {missing_fams[:5]}")

    # --- totals ---------------------------------------------------------------
    values = sorted(r["value_count"] for r in rows.values())
    total_bytes = sum(r["sample_size_bytes"] for r in rows.values())
    median = values[len(values) // 2] if len(values) % 2 else (values[len(values) // 2 - 1] + values[len(values) // 2]) / 2
    if series["sample_count"] != len(rows):
        fail(f"manifest sample_count {series['sample_count']} != realized {len(rows)}")
    if series["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != realized {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    if median < 1000 or sum(values) < 10000:
        fail("below acceptance floor")
    stats = json.loads(args.stats.read_text(encoding="utf-8"))
    if stats["sample_count"] != len(rows) or stats["total_size_bytes"] != total_bytes:
        fail("ingest stats disagree with realized output")
    src_sha = hashlib.sha256()
    with args.full_region.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            src_sha.update(chunk)
    if src_sha.hexdigest() != stats["source_sha256"]:
        fail("source archive changed since build")
    pinned = {r["id"]: r.get("sha256", "") for r in manifest["resources"]}
    if src_sha.hexdigest() != pinned.get("rfam_full_region"):
        fail("source archive does not match the SHA-256 pinned in manifest.toml")
    fam_sha = hashlib.sha256(args.family.read_bytes()).hexdigest()
    if fam_sha != pinned.get("rfam_family_table"):
        fail("family.txt.gz does not match the SHA-256 pinned in manifest.toml")
    agg = hashlib.sha256()
    with args.index.open(encoding="utf-8") as fh:
        for line in fh:
            with (data_root / json.loads(line)["sample_path"]).open("rb") as sf:
                for chunk in iter(lambda: sf.read(1 << 20), b""):
                    agg.update(chunk)
    if agg.hexdigest() != stats["aggregate_sha256"]:
        fail("aggregate sha256 mismatch")
    print(f"verify_ok samples={len(rows)} values={sum(values)} bytes={total_bytes} "
          f"median={median} source_rows={total_rows} families={len(done)} printed_zero_rows={zero_kept} "
          f"aggregate_sha256={agg.hexdigest()}")


if __name__ == "__main__":
    main()
