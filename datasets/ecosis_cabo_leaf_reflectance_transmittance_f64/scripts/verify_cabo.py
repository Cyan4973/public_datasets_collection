#!/usr/bin/env python3
"""Independent verifier for ecosis_cabo_leaf_reflectance_transmittance_f64.

Re-reads the downloaded CSVs with its own column logic, re-applies the same
missing-value / duplicate policy, and checks every emitted sample byte for
byte against the source decimals. Also checks:
  - index schema and sample sizes, sample_count / total_size vs manifest
  - decimal fidelity: each <=15-significant-digit source token is recovered
    exactly by formatting the stored double with 15 significant digits
  - float32 non-representability (guards against an f32 round trip)
  - value range (decimal fractions, no percent block), no degenerate spectra
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
from decimal import Decimal
from pathlib import Path

DATASET_ID = "ecosis_cabo_leaf_reflectance_transmittance_f64"
FILES = {"leaf_reflectance_f64": "ref_spec.csv", "leaf_transmittance_f64": "trans_spec.csv"}
BANDS = 2001
NA = {"", "NA", "NaN", "nan", "Inf", "-Inf", "inf", "-inf"}

csv.field_size_limit(1 << 24)


def sig_digits(token: str) -> int:
    t = token.strip().lstrip("+-")
    if "e" in t or "E" in t:
        t = t.split("e")[0].split("E")[0]
    digits = t.replace(".", "").lstrip("0")
    return len(digits.rstrip("0")) if "." in t else len(digits)


def expected_samples(csv_path: Path):
    """Yield (row_number, sample_id, tokens) for rows kept by the policy."""
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        # Locate the band block from the end of the header, independently of build.
        band_cols = header[-BANDS:]
        if band_cols != [str(400 + i) for i in range(BANDS)]:
            raise SystemExit(f"{csv_path}: last {BANDS} header columns are not 400..2400")
        if "400" in header[:-BANDS]:
            raise SystemExit(f"{csv_path}: duplicate band column names")
        seen = set()
        for n, row in enumerate(reader, start=1):
            tokens = row[-BANDS:]
            if len(row) != len(header):
                raise SystemExit(f"{csv_path}: row {n} field count mismatch")
            if any(t.strip() in NA for t in tokens):
                yield n, row[0], None, "missing"
                continue
            key = hashlib.sha256(struct.pack(f"<{BANDS}d", *map(float, tokens))).digest()
            if key in seen:
                yield n, row[0], None, "duplicate"
                continue
            seen.add(key)
            yield n, row[0], tokens, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    by_series: dict[str, list[dict]] = {}
    for r in rows:
        for key, want in (("dataset_id", DATASET_ID), ("numeric_kind", "float"), ("bit_width", 64),
                          ("endianness", "little"), ("element_size_bytes", 8), ("value_count", BANDS),
                          ("sample_size_bytes", BANDS * 8)):
            if r.get(key) != want:
                raise SystemExit(f"index row {r.get('sample_path')}: {key}={r.get(key)!r}, expected {want!r}")
        by_series.setdefault(r["series_id"], []).append(r)
    if set(by_series) != set(FILES):
        raise SystemExit(f"index series {sorted(by_series)} != {sorted(FILES)}")

    man_series = {s["id"]: s for s in manifest["series"]}
    grand_tokens = grand_faithful = grand_f32 = 0
    for series_id, csv_name in FILES.items():
        index_rows = by_series[series_id]
        kept = []
        skipped = {"missing": 0, "duplicate": 0}
        for n, sid, tokens, reason in expected_samples(downloads / csv_name):
            if tokens is None:
                skipped[reason] += 1
            else:
                kept.append((n, sid, tokens))
        if len(kept) != len(index_rows):
            raise SystemExit(f"{series_id}: policy keeps {len(kept)} rows, index has {len(index_rows)}")
        gmin, gmax = math.inf, -math.inf
        total = 0
        for (n, sid, tokens), r in zip(kept, index_rows):
            if r["source_row"] != n or r["sample_id"] != sid:
                raise SystemExit(f"{series_id}: index order mismatch at source row {n}")
            path = data_root / r["sample_path"]
            raw = path.read_bytes()
            if len(raw) != BANDS * 8:
                raise SystemExit(f"{path}: size {len(raw)}")
            stored = struct.unpack(f"<{BANDS}d", raw)
            for tok, x in zip(tokens, stored):
                if x != float(tok):
                    raise SystemExit(f"{path}: stored {x!r} != source token {tok}")
                if not math.isfinite(x) or abs(x) > 1.5:
                    raise SystemExit(f"{path}: implausible value {x!r}")
                if sig_digits(tok) <= 15:
                    grand_tokens += 1
                    if Decimal(format(x, ".15g")) == Decimal(tok):
                        grand_faithful += 1
                if struct.unpack("<f", struct.pack("<f", x))[0] == x:
                    grand_f32 += 1
            if len(set(stored)) < 100 or max(stored) - min(stored) < 1e-3:
                raise SystemExit(f"{path}: degenerate spectrum")
            if hashlib.sha256(raw).hexdigest() != r["sha256"]:
                raise SystemExit(f"{path}: sha256 mismatch with index")
            if r["min"] != min(stored) or r["max"] != max(stored):
                raise SystemExit(f"{path}: index min/max mismatch")
            gmin, gmax = min(gmin, min(stored)), max(gmax, max(stored))
            total += len(raw)
        ms = man_series[series_id]
        if ms["sample_count"] != len(index_rows) or ms["total_size_bytes"] != total:
            raise SystemExit(f"{series_id}: manifest sample_count/total_size_bytes "
                             f"{ms['sample_count']}/{ms['total_size_bytes']} != realized {len(index_rows)}/{total}")
        if gmax <= 0.2 or gmax > 1.0:
            raise SystemExit(f"{series_id}: maximum {gmax} not consistent with decimal-fraction spectra")
        print(f"verify_series_ok series={series_id} samples={len(index_rows)} bytes={total} "
              f"skipped_missing={skipped['missing']} skipped_duplicate={skipped['duplicate']} min={gmin!r} max={gmax!r}")
    if grand_tokens == 0 or grand_faithful != grand_tokens:
        raise SystemExit(f"decimal fidelity failure: {grand_faithful}/{grand_tokens}")
    if grand_f32 > grand_tokens // 1000:
        raise SystemExit(f"{grand_f32} values are float32-representable; f32 round trip suspected")
    print(f"verify_decimal_fidelity tokens_le15_digits={grand_tokens} exact={grand_faithful} f32_representable={grand_f32}")
    print(f"verify_ok samples={len(rows)} bytes={sum(r['sample_size_bytes'] for r in rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
