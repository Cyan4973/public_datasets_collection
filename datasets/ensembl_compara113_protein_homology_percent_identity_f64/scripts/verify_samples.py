#!/usr/bin/env python3
"""Independent verification of the Compara percent-identity float64 samples.

Re-derives every sample from the downloaded prefix with a different parse
path than build_samples.py (text decode + csv.DictReader keyed on the header
name 'identity', Decimal-based lattice check) and requires byte equality.
Also checks: index fields and totals, manifest sample_count/total_size_bytes,
no orphan or duplicate samples, the same missing-value policy (NULL / NaN /
non-numeric identity is fatal, nothing dropped), the [0, 100] range, the
6-significant-digit print lattice, repository floors, and degeneracy
(non-constant, distinct fraction >= 5%, mode share <= 50%, longest identical
run <= 1000).
"""
import argparse
import csv
import hashlib
import io
import json
import struct
import sys
import tomllib
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "ensembl_compara113_protein_homology_percent_identity_f64"
SERIES_ID = "identity_f64"
PREFIX_BYTES = 8388608
EXPECTED_SPECIES = 200
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count",
              "float_format"]

errors = []


def err(msg):
    errors.append(msg)
    print("ERROR:", msg)


def rederive(raw: bytes, species: str):
    text = raw.decode("ascii")
    end = text.rindex("\n") + 1
    reader = csv.DictReader(io.StringIO(text[:end], newline=""), delimiter="\t",
                            quoting=csv.QUOTE_NONE)
    if "identity" not in (reader.fieldnames or []):
        raise ValueError("no identity column")
    vals = []
    for row in reader:
        if None in row or len(row) != 15:
            raise ValueError(f"row {reader.line_num}: wrong field count")
        if row["species"] != species:
            raise ValueError(f"row {reader.line_num}: species {row['species']!r}")
        s = row["identity"]
        try:
            d = Decimal(s)
        except InvalidOperation:
            raise ValueError(f"row {reader.line_num}: identity {s!r} not numeric")
        if not d.is_finite() or d < 0 or d > 100:
            raise ValueError(f"row {reader.line_num}: identity {s!r} outside [0,100]")
        # Compara prints identity with at most 6 significant digits
        digits = len(d.normalize().as_tuple().digits)
        if d != 0 and digits > 6:
            raise ValueError(f"row {reader.line_num}: identity {s!r} has {digits} significant digits")
        vals.append(float(s))
    return vals


def longest_run(v):
    best = run = 1
    for i in range(1, len(v)):
        run = run + 1 if v[i] == v[i - 1] else 1
        if run > best:
            best = run
    return best


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--recipe-dir", required=True, type=Path)
    a = ap.parse_args()
    root = a.data_root
    manifest = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    pins = [l.split("\t")[0] for l in (a.recipe_dir / "scripts" / "pins.tsv").read_text().splitlines()
            if l and not l.startswith("#")]
    if len(pins) != EXPECTED_SPECIES or len(set(pins)) != len(pins):
        err(f"pins: {len(pins)} entries ({len(set(pins))} unique), expected {EXPECTED_SPECIES}")

    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    by_sp = {}
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                err(f"index row missing {k}: {r.get('sample_path')}")
        if (r.get("dataset_id"), r.get("series_id"), r.get("numeric_kind"), r.get("bit_width"),
                r.get("endianness"), r.get("element_size_bytes"), r.get("float_format")) != (
                DATASET_ID, SERIES_ID, "float", 64, "little", 8, "ieee754"):
            err(f"index row has wrong type fields: {r.get('sample_path')}")
        by_sp[r.get("species_dir")] = r
    if sorted(by_sp) != sorted(pins) or len(rows) != len(pins):
        err(f"index species set differs from pins ({len(rows)} rows)")

    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.glob("*"))
    expected_files = sorted(f"{sp}.f64" for sp in pins)
    if on_disk != expected_files:
        extra = set(on_disk) - set(expected_files)
        missing = set(expected_files) - set(on_disk)
        err(f"sample dir mismatch: extra={sorted(extra)[:5]} missing={sorted(missing)[:5]}")

    total_values = total_bytes = 0
    counts = []
    hashes = {}
    for sp in pins:
        r = by_sp.get(sp)
        if r is None:
            continue
        raw = (root / "downloads" / DATASET_ID / "prefix" / f"{sp}.prefix.tsv").read_bytes()
        if len(raw) != PREFIX_BYTES:
            err(f"{sp}: prefix has {len(raw)} bytes")
            continue
        if hashlib.sha256(raw).hexdigest() != r.get("source_prefix_sha256"):
            err(f"{sp}: prefix sha256 differs from index")
        try:
            vals = rederive(raw, sp)
        except ValueError as e:
            err(f"{sp}: {e}")
            continue
        expect = b"".join(struct.pack("<d", v) for v in vals)
        got = (root / r["sample_path"]).read_bytes()
        if got != expect:
            err(f"{sp}: sample bytes differ from independent re-derivation")
            continue
        n = len(vals)
        if r["value_count"] != n or r["sample_size_bytes"] != 8 * n or len(got) != 8 * n:
            err(f"{sp}: index counts wrong")
        if r.get("min") != min(vals) or r.get("max") != max(vals):
            err(f"{sp}: index min/max wrong")
        h = hashlib.sha256(got).hexdigest()
        if h != r.get("sha256"):
            err(f"{sp}: index sha256 wrong")
        if h in hashes:
            err(f"{sp}: duplicate of {hashes[h]}")
        hashes[h] = sp
        distinct = len(set(vals))
        mode = max(_count(vals).values())
        run = longest_run(vals)
        if distinct < 2:
            err(f"{sp}: constant series")
        if distinct / n < 0.05:
            err(f"{sp}: distinct fraction {distinct / n:.3f} < 0.05")
        if mode / n > 0.5:
            err(f"{sp}: one value fills {mode / n:.2%}")
        if run > 1000:
            err(f"{sp}: identical run {run} > 1000")
        total_values += n
        total_bytes += len(got)
        counts.append(n)

    counts.sort()
    median = counts[len(counts) // 2] if counts else 0
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        err("manifest: identity_f64 series not found exactly once")
    else:
        s = series[0]
        if s.get("sample_count") != len(rows):
            err(f"manifest sample_count {s.get('sample_count')} != {len(rows)}")
        if s.get("total_size_bytes") != total_bytes:
            err(f"manifest total_size_bytes {s.get('total_size_bytes')} != {total_bytes}")
    if not (total_values >= 10000 or total_bytes >= 100000):
        err("aggregate floor not met")
    if median < 1000:
        err(f"median sample {median} < 1000 values")
    if total_bytes > 1_000_000_000:
        err("primary output exceeds 1e9 bytes")

    print(json.dumps({"samples": len(counts), "total_values": total_values, "total_bytes": total_bytes,
                      "min_values": counts[0] if counts else 0, "median_values": median,
                      "max_values": counts[-1] if counts else 0, "errors": len(errors)}))
    return 1 if errors else 0


def _count(vals):
    c = {}
    for v in vals:
        c[v] = c.get(v, 0) + 1
    return c


if __name__ == "__main__":
    sys.exit(main())
