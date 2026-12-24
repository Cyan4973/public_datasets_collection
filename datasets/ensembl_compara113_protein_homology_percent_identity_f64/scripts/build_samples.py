#!/usr/bin/env python3
"""Build float64 percent-identity samples from the downloaded 8 MiB prefixes.

For each pinned species (scripts/pins.tsv order): check the prefix sha256
against downloads/<id>/SHA256SUMS, cut at the last newline, drop the header,
locate the column named exactly 'identity' (never 'homology_identity'), and
pack float(identity) of every complete row, in stored order, as little-endian
IEEE-754 float64 to samples/<id>/identity_f64/<species_dir>.f64.

Fatal: wrong header, a row without 15 fields, species != directory, a
non-numeric / NULL / NaN identity, a value outside [0, 100], or a value that
does not round-trip through '%.6g' (the Compara 6-significant-digit print
rule).
"""
import argparse
import collections
import hashlib
import json
import math
import os
import struct
import sys
from pathlib import Path

DATASET_ID = "ensembl_compara113_protein_homology_percent_identity_f64"
SERIES_ID = "identity_f64"
PREFIX_BYTES = 8388608
EXPECTED_SPECIES = 200


def read_pins(path):
    pins = []
    for line in open(path, encoding="utf-8"):
        if not line.strip() or line.startswith("#"):
            continue
        d, full, bsum, blocks, lastmod = line.rstrip("\n").split("\t")
        pins.append({"species_dir": d, "full_size": int(full), "bsd_sum": bsum,
                     "bsd_blocks": int(blocks), "last_modified": lastmod})
    return pins


def read_sha256sums(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        h, name = line.rstrip("\n").split("  ", 1)
        out[name] = h
    return out


def parse_prefix(data: bytes, species: str):
    cut = data.rfind(b"\n")
    if cut < 0:
        raise ValueError("no complete line")
    lines = data[: cut + 1].split(b"\n")[:-1]
    header = lines[0].split(b"\t")
    if len(header) != 15 or header.count(b"identity") != 1:
        raise ValueError(f"unexpected header {lines[0][:200]!r}")
    ci = header.index(b"identity")
    cs = header.index(b"species")
    ct = header.index(b"homology_type")
    sp = species.encode()
    vals = []
    types = collections.Counter()
    for n, line in enumerate(lines[1:], start=2):
        f = line.split(b"\t")
        if len(f) != 15:
            raise ValueError(f"line {n}: {len(f)} fields")
        if f[cs] != sp:
            raise ValueError(f"line {n}: species {f[cs]!r}")
        s = f[ci]
        try:
            v = float(s)
        except ValueError:
            raise ValueError(f"line {n}: identity {s!r} not numeric (NULL policy: fatal)")
        if math.isnan(v) or not (0.0 <= v <= 100.0):
            raise ValueError(f"line {n}: identity {s!r} outside [0,100]")
        if float("%.6g" % v) != v:
            raise ValueError(f"line {n}: identity {s!r} is not a 6-significant-digit value")
        vals.append(v)
        types[f[ct].decode()] += 1
    return vals, types, len(data) - cut - 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--pins", required=True, type=Path)
    a = ap.parse_args()

    dl = a.data_root / "downloads" / DATASET_ID
    out_dir = a.data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = a.data_root / "index" / DATASET_ID
    filt_dir = a.data_root / "filtered" / DATASET_ID
    pins = read_pins(a.pins)
    if len(pins) != EXPECTED_SPECIES:
        print(f"FATAL: {len(pins)} pins, expected {EXPECTED_SPECIES}", file=sys.stderr)
        return 1
    sums = read_sha256sums(dl / "SHA256SUMS")

    out_dir.mkdir(parents=True, exist_ok=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.f64"):
        old.unlink()

    rows = []
    seen = {}
    all_types = collections.Counter()
    total_values = 0
    total_bytes = 0
    for p in pins:
        sp = p["species_dir"]
        name = f"{sp}.prefix.tsv"
        data = (dl / "prefix" / name).read_bytes()
        if len(data) != PREFIX_BYTES:
            raise SystemExit(f"FATAL: {name} has {len(data)} bytes")
        psha = hashlib.sha256(data).hexdigest()
        if sums.get(name) != psha:
            raise SystemExit(f"FATAL: {name} sha256 {psha} != SHA256SUMS {sums.get(name)}")
        try:
            vals, types, trailing = parse_prefix(data, sp)
        except ValueError as e:
            raise SystemExit(f"FATAL: {sp}: {e}")
        payload = struct.pack(f"<{len(vals)}d", *vals)
        ssha = hashlib.sha256(payload).hexdigest()
        if ssha in seen:
            raise SystemExit(f"FATAL: {sp} sample byte-identical to {seen[ssha]}")
        seen[ssha] = sp
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sp}.f64"
        tmp = a.data_root / (rel + ".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, a.data_root / rel)
        all_types.update(types)
        total_values += len(vals)
        total_bytes += len(payload)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "species_dir": sp,
            "source_url": f"https://ftp.ensembl.org/pub/release-113/tsv/ensembl-compara/homologies/{sp}/Compara.113.protein_default.homologies.tsv",
            "source_byte_range": f"0-{PREFIX_BYTES - 1}",
            "source_full_size": p["full_size"],
            "source_prefix_sha256": psha,
            "trailing_partial_bytes_dropped": trailing,
            "sha256": ssha,
            "min": min(vals),
            "max": max(vals),
            "distinct_values": len(set(vals)),
            "homology_type_counts": dict(sorted(types.items())),
        })
        print(f"{sp}: values={len(vals)} distinct={len(set(vals))} min={min(vals)} max={max(vals)}")

    with open(idx_dir / "samples.jsonl.tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx_dir / "samples.jsonl.tmp", idx_dir / "samples.jsonl")
    counts = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "total_values": total_values,
        "total_bytes": total_bytes,
        "min_values": counts[0],
        "median_values": counts[len(counts) // 2],
        "max_values": counts[-1],
        "homology_type_counts": dict(sorted(all_types.items())),
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(json.dumps(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
