#!/usr/bin/env python3
"""Decode each pinned local GALEX GR6 MIS NUV -nd-int.fits.gz into one raw LE float32 sample."""
import argparse
import array
import collections
import hashlib
import json
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import galex_fits as gf  # noqa: E402

DATASET_ID = "mast_galex_gr6_mis_nuv_visit_intensity_map_f32"
SERIES_ID = "galex_gr6_mis_nuv_visit_intensity_f32"
EXPECTED_SAMPLES = 16
MAX_ZERO_FRACTION = 0.80
MAX_NONFINITE_FRACTION = 0.01
MAX_NEGATIVE_FRACTION = 0.01
MIN_DISTINCT = 10000


def stats_from_bits(le_bytes):
    """Statistics computed from the STORED little-endian float32 bit patterns."""
    bits = array.array("I")
    bits.frombytes(le_bytes)
    if sys.byteorder != "little":
        bits.byteswap()
    counts = collections.Counter(bits)
    zero = counts.get(0, 0) + counts.get(0x80000000, 0)
    nonfinite = sum(c for b, c in counts.items() if (b & 0x7F800000) == 0x7F800000)
    finite_vals = []
    negative = 0
    total = 0.0
    for b, c in counts.items():
        if (b & 0x7F800000) == 0x7F800000:
            continue
        v = struct.unpack("<f", struct.pack("<I", b))[0]
        finite_vals.append(v)
        if v < 0:
            negative += c
        total += v * c
    n = len(bits)
    nz = n - zero - nonfinite
    return {
        "zero_count": zero,
        "nonfinite_count": nonfinite,
        "negative_count": negative,
        "distinct_bit_patterns": len(counts),
        "min": min(finite_vals),
        "max": max(finite_vals),
        "mean": total / (n - nonfinite),
        "nonzero_mean": total / nz if nz else 0.0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = args.data_dir
    rows = gf.read_sources(os.path.join(args.recipe_dir, "sources.tsv"))
    if len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"FATAL sources.tsv has {len(rows)} rows, expected {EXPECTED_SAMPLES}")
    dl = os.path.join(data, "downloads", DATASET_ID)
    plan = {}
    with open(os.path.join(dl, "download_plan.tsv"), encoding="utf-8") as fh:
        fh.readline()
        for line in fh:
            name, size, etag, sha = line.rstrip("\n").split("\t")
            plan[name] = sha
    out_dir = os.path.join(data, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data, "index", DATASET_ID)
    filt_dir = os.path.join(data, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for stale in os.listdir(out_dir):
        if stale.endswith(".f32"):
            os.remove(os.path.join(out_dir, stale))
    index_rows = []
    seen = {}
    for row in rows:
        name = row["name"]
        gz = os.path.join(dl, "nd_int", name)
        sha = gf.sha256_file(gz)
        if plan.get(name) != sha:
            raise SystemExit(f"FATAL {name} sha256 {sha} != download_plan {plan.get(name)}")
        buf = gf.load_gz(gz)
        h, hb, raw = gf.parse_header(buf)
        exptime = gf.check_regime(h, row["tile"])
        if hb != int(row["header_bytes"]) or hashlib.sha256(raw).hexdigest() != row["header_sha256"]:
            raise SystemExit(f"FATAL {name} header differs from discovery pin")
        le = gf.decode_le(buf, hb)
        del buf
        st = stats_from_bits(le)
        n = gf.NAXIS * gf.NAXIS
        problems = []
        if st["zero_count"] / n > MAX_ZERO_FRACTION:
            problems.append(f"zero fraction {st['zero_count'] / n:.3f}")
        if st["nonfinite_count"] / n > MAX_NONFINITE_FRACTION:
            problems.append(f"non-finite fraction {st['nonfinite_count'] / n:.4f}")
        if st["negative_count"] / n > MAX_NEGATIVE_FRACTION:
            problems.append(f"negative fraction {st['negative_count'] / n:.4f}")
        if st["distinct_bit_patterns"] < MIN_DISTINCT or st["min"] == st["max"]:
            problems.append(f"degenerate ({st['distinct_bit_patterns']} distinct)")
        if problems:
            raise SystemExit(f"FATAL {name}: " + "; ".join(problems))
        sample_sha = hashlib.sha256(le).hexdigest()
        if sample_sha in seen:
            raise SystemExit(f"FATAL {name} duplicates {seen[sample_sha]}")
        seen[sample_sha] = name
        stem = name[: -len(".fits.gz")]
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, stem + ".f32")
        with open(os.path.join(data, rel + ".part"), "wb") as fh:
            fh.write(le)
        os.replace(os.path.join(data, rel + ".part"), os.path.join(data, rel))
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 32,
            "endianness": "little",
            "float_format": "ieee754",
            "element_size_bytes": 4,
            "sample_size_bytes": len(le),
            "value_count": n,
            "shape": [gf.NAXIS, gf.NAXIS],
            "axes": ["image_row_dec", "image_column_ra"],
            "source_name": name,
            "source_key": row["key"],
            "source_gz_sha256": sha,
            "tile": row["tile"],
            "visit": 1,
            "exptime_s": exptime,
            "grelease": row["grelease"],
            "obs_date": row["obs_date"],
            "ra_cent": float(row["ra_cent"]),
            "dec_cent": float(row["dec_cent"]),
            "glon": float(row["glon"]),
            "glat": float(row["glat"]),
            "sample_sha256": sample_sha,
        }
        rec.update(st)
        index_rows.append(rec)
        print(f"sample {stem} exptime={exptime} glat={row['glat']} zero_frac={st['zero_count'] / n:.4f} "
              f"distinct={st['distinct_bit_patterns']} min={st['min']!r} max={st['max']!r} "
              f"nonfinite={st['nonfinite_count']} negative={st['negative_count']}")
    idx_path = os.path.join(idx_dir, "samples.jsonl")
    with open(idx_path + ".part", "w", encoding="utf-8") as fh:
        for rec in index_rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    os.replace(idx_path + ".part", idx_path)
    total = sum(r["sample_size_bytes"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_size_bytes": total,
        "total_values": sum(r["value_count"] for r in index_rows),
        "zero_fraction": sum(r["zero_count"] for r in index_rows) / sum(r["value_count"] for r in index_rows),
        "glat_range": [min(r["glat"] for r in index_rows), max(r["glat"] for r in index_rows)],
        "exptime_range": [min(r["exptime_s"] for r in index_rows), max(r["exptime_s"] for r in index_rows)],
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True)
    print(f"built samples={len(index_rows)} bytes={total} zero_fraction={summary['zero_fraction']:.4f}")
    if math.isnan(summary["zero_fraction"]):
        raise SystemExit("FATAL bad summary")


if __name__ == "__main__":
    main()
