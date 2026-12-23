#!/usr/bin/env python3
"""Build little-endian uint32 annual irrigation abstraction volumes from local
Hub'Eau BNPE chronicle pages (stdlib only, no network).

One sample per abstraction year: every retained IRR abstraction-structure
volume of that year, ordered by (code_ouvrage, code_mode_obtention_volume,
volume). An auxiliary, aligned series stores the numeric part of code_ouvrage.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import struct
from pathlib import Path

DATASET_ID = "hubeau_prelevements_bnpe_irrigation_annual_volume_m3_u32"
PRIMARY = "bnpe_irrigation_annual_volume_m3_u32"
AUX = "bnpe_irrigation_ouvrage_code_number_u32"
KEEP_MODES = {"MED", "MES"}
U32_MAX = 2**32 - 1
MAX_IDENTICAL = 10  # per year; identical (code, mode, volume) duplicates beyond this are fatal
MAX_NEGATIVE = 10  # per year; more negative retained-candidate volumes is fatal


def load_year_rows(page_dir: Path, year: int, entry: dict) -> list[dict]:
    rows: list[dict] = []
    for item in entry["files"]:
        path = page_dir / item["file"]
        raw = path.read_bytes()
        if len(raw) != item["bytes"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
            raise SystemExit(f"{path}: size/sha256 differs from retrieval_manifest.json")
        doc = json.loads(raw)
        if doc["count"] != entry["api_count"]:
            raise SystemExit(f"{path}: count {doc['count']} != manifest {entry['api_count']}")
        rows.extend(doc["data"])
    if len(rows) != entry["api_count"]:
        raise SystemExit(f"year {year}: {len(rows)} rows != api_count {entry['api_count']}")
    return rows


def classify(row: dict) -> str:
    """Return 'keep' or the drop reason. Order of tests is part of the policy."""
    if row["code_statut_instruction"] != "REA":
        return "drop_not_realised"
    if row["volume"] is None:
        return "drop_null_volume"
    if row["code_mode_obtention_volume"] not in KEEP_MODES:
        return f"drop_mode_{row['code_mode_obtention_volume']}"
    if str(row["code_statut_volume"]) == "3" or str(row["code_qualification_volume"]) == "2":
        return "drop_flagged_incorrect"
    volume = row["volume"]
    if isinstance(volume, (int, float)) and not isinstance(volume, bool) and volume < 0:
        # A withdrawn volume cannot be negative; the single occurrence seen
        # (2008, AELB, -79300) is a charge-regularisation artefact. Dropped and
        # counted, never clamped or sign-flipped; more than MAX_NEGATIVE per
        # year is fatal.
        return "drop_negative_volume"
    return "keep"


def exact_u32(volume, context: str) -> int:
    if isinstance(volume, bool) or not isinstance(volume, (int, float)):
        raise SystemExit(f"{context}: non-numeric volume {volume!r}")
    if isinstance(volume, float) and not volume.is_integer():
        raise SystemExit(f"{context}: fractional volume {volume!r} (no rounding policy)")
    value = int(volume)
    if not 0 <= value <= U32_MAX:
        raise SystemExit(f"{context}: volume {value} outside uint32")
    return value


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True, type=Path)
    args = parser.parse_args()
    root: Path = args.data_root
    download_dir = root / "downloads" / DATASET_ID
    page_dir = download_dir / "chroniques"
    retrieval = json.loads((download_dir / "retrieval_manifest.json").read_text(encoding="utf-8"))
    samples_root = root / "samples" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    for directory in (samples_root / PRIMARY, samples_root / AUX, index_path.parent, stats_path.parent):
        directory.mkdir(parents=True, exist_ok=True)
    for stale in list((samples_root / PRIMARY).glob("*.u32")) + list((samples_root / AUX).glob("*.u32")):
        stale.unlink()

    index_rows: list[dict] = []
    stats: dict = {"dataset_id": DATASET_ID, "years": {}, "retrieval_manifest_written_utc": retrieval["manifest_written_utc"]}
    aggregate = hashlib.sha256()
    for year_key in sorted(retrieval["years"], key=int):
        year = int(year_key)
        entry = retrieval["years"][year_key]
        rows = load_year_rows(page_dir, year, entry)
        reasons: collections.Counter = collections.Counter()
        fractional_dropped = 0
        kept: list[tuple[str, str, int]] = []
        for row in rows:
            reason = classify(row)
            reasons[reason] += 1
            if reason != "keep":
                volume = row["volume"]
                if isinstance(volume, float) and not volume.is_integer():
                    fractional_dropped += 1
                continue
            value = exact_u32(row["volume"], f"year {year} {row['code_ouvrage']}")
            kept.append((row["code_ouvrage"], row["code_mode_obtention_volume"], value))
        if reasons["drop_negative_volume"] > MAX_NEGATIVE:
            raise SystemExit(f"year {year}: {reasons['drop_negative_volume']} negative volumes exceed MAX_NEGATIVE")
        # A structure-year listed twice with the same mode and the same volume,
        # differing only in validation-status codes (one case: 2011 AESN
        # OPR0000038850, status 0/qual 4 and status 1/qual 1), is one record
        # duplicated by the register: keep a single copy (nothing is summed,
        # the volumes are equal) and count the extra copy.
        n_before = len(kept)
        kept = sorted(set(kept))
        n_identical = n_before - len(kept)
        if n_identical:
            reasons["keep"] -= n_identical
            reasons["drop_identical_status_variant"] += n_identical
        if n_identical > MAX_IDENTICAL:
            raise SystemExit(f"year {year}: {n_identical} identical (code_ouvrage, mode, volume) rows exceed MAX_IDENTICAL")
        per_code = collections.Counter(code for code, _, _ in kept)
        values = [value for _, _, value in kept]
        codes = []
        for code, _, _ in kept:
            number = int(code[3:])
            if number > U32_MAX:
                raise SystemExit(f"year {year}: code_ouvrage {code} does not fit the uint32 auxiliary series")
            codes.append(number)
        n = len(values)
        if n < 1000:
            raise SystemExit(f"year {year}: only {n} retained values")
        primary_bytes = struct.pack(f"<{n}I", *values)
        aux_bytes = struct.pack(f"<{n}I", *codes)
        name = f"annee_{year}.u32"
        (samples_root / PRIMARY / name).write_bytes(primary_bytes)
        (samples_root / AUX / name).write_bytes(aux_bytes)
        aggregate.update(primary_bytes)
        fill_value, fill_count = collections.Counter(values).most_common(1)[0]
        for sid, payload, role in ((PRIMARY, primary_bytes, "primary"), (AUX, aux_bytes, "auxiliary")):
            index_rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "role": role,
                    "sample_path": f"samples/{DATASET_ID}/{sid}/{name}",
                    "numeric_kind": "uint",
                    "bit_width": 32,
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "sample_size_bytes": len(payload),
                    "value_count": n,
                    "year": year,
                    "source_rows": len(rows),
                    "min": min(values) if sid == PRIMARY else min(codes),
                    "max": max(values) if sid == PRIMARY else max(codes),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            )
        stats["years"][year_key] = {
            "api_count": entry["api_count"],
            "kept": n,
            "reasons": dict(sorted(reasons.items())),
            "fractional_volumes_in_dropped_rows": fractional_dropped,
            "zeros": values.count(0),
            "zero_fraction": round(values.count(0) / n, 6),
            "top_value": fill_value,
            "top_value_fraction": round(fill_count / n, 6),
            "distinct_values": len(set(values)),
            "above_65535": sum(1 for v in values if v > 65535),
            "above_16777215": sum(1 for v in values if v > 16777215),
            "multiple_of_10_fraction": round(sum(1 for v in values if v % 10 == 0) / n, 6),
            "below_10000_fraction": round(sum(1 for v in values if v < 10000) / n, 6),
            "max": max(values),
            "structures_with_multiple_kept_rows": sum(1 for c in per_code.values() if c > 1),
            "extra_rows_from_multi_row_structures": sum(c - 1 for c in per_code.values() if c > 1),
        }
        print(f"year={year} api_count={entry['api_count']} kept={n} reasons={dict(sorted(reasons.items()))} "
              f"zeros={values.count(0)} max={max(values)} top_fill={fill_count / n:.4f}")

    primary_rows = [r for r in index_rows if r["role"] == "primary"]
    stats["totals"] = {
        "samples": len(primary_rows),
        "primary_values": sum(r["value_count"] for r in primary_rows),
        "primary_bytes": sum(r["sample_size_bytes"] for r in primary_rows),
        "aux_bytes": sum(r["sample_size_bytes"] for r in index_rows if r["role"] == "auxiliary"),
        "primary_aggregate_sha256": aggregate.hexdigest(),
    }
    index_path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("totals " + json.dumps(stats["totals"], sort_keys=True))


if __name__ == "__main__":
    main()
