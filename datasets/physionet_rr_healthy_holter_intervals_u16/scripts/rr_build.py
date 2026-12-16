#!/usr/bin/env python3
"""Build the RR-interval uint16 samples from local files only.

For each of the 147 subject files (numeric subject-ID order; the pinned
byte-identical copy 404.txt of 403.txt is skipped): re-check its
sha256 against SHA256SUMS.txt, parse it strictly (positive decimal integers,
<= 65535, fatal otherwise), and write the values unchanged as one
little-endian uint16 sample. No resampling, filtering, clipping, unit change
or concatenation across subjects. Also writes per-sample and global
disclosure statistics (range, distinct values, delta entropy, 1000/128 ms
lattice adherence, distinct-value step histogram).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rr_common import (  # noqa: E402
    DATASET_ID,
    EXPECTED_FILES,
    EXPECTED_PRIMARY_BYTES,
    EXPECTED_PRIMARY_VALUES,
    EXPECTED_SOURCE_BYTES,
    LATTICE_STEP_MS,
    MIN_CHANGE_FRACTION,
    MIN_DISTINCT,
    MIN_VALUES,
    NATURAL_RECORD_KIND,
    SERIES_ID,
    SHA256SUMS_SHA256,
    SOURCE_DUPLICATES,
    entropy_bits,
    lattice_on,
    parse_rr_text,
    read_sums,
    sha256_file,
    subject_files,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    data_root: Path = args.data_root.resolve()
    download_dir = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    series_dir = samples_root / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"

    sums_path = download_dir / "SHA256SUMS.txt"
    if sha256_file(sums_path) != SHA256SUMS_SHA256:
        raise SystemExit("SHA256SUMS.txt does not match the pinned sha256; re-run download.sh")
    sums = read_sums(sums_path)
    names = subject_files(sums)
    if len(names) != EXPECTED_FILES:
        raise SystemExit(f"expected {EXPECTED_FILES} subject files, found {len(names)}")

    if samples_root.exists():
        for stale in samples_root.rglob("*.bin"):
            stale.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, object]] = []
    global_values: Counter = Counter()
    global_deltas: Counter = Counter()
    source_bytes = 0
    total_values = 0
    total_bytes = 0
    lattice_on_total = 0
    seen_digests: dict[str, str] = {}
    skipped_duplicates: list[dict[str, str]] = []
    for name in names:
        subject_id = name[:-4]
        path = download_dir / "rr" / name
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != sums[name]:
            raise SystemExit(f"{name}: sha256 differs from SHA256SUMS.txt; re-run download.sh")
        source_bytes += len(data)
        values = parse_rr_text(data, name)
        original = SOURCE_DUPLICATES.get(name)
        if original is not None:
            if sums.get(original) != sums[name]:
                raise SystemExit(f"{name}: pinned source duplicate no longer matches {original}")
            skipped_duplicates.append({"source_file": name, "duplicate_of": original, "sha256": sums[name]})
            continue
        count = len(values)
        counts = Counter(values)
        deltas = Counter(b - a for a, b in zip(values, values[1:]))
        changes = count - 1 - deltas.get(0, 0)
        distinct = len(counts)
        if (
            count < MIN_VALUES
            or distinct < MIN_DISTINCT
            or changes < MIN_CHANGE_FRACTION * (count - 1)
        ):
            raise SystemExit(f"{name}: degenerate RR series (n={count} distinct={distinct} changes={changes})")

        packed = array("H", values)
        if sys.byteorder != "little":
            packed.byteswap()
        payload = packed.tobytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_digests:
            raise SystemExit(f"{name}: duplicate sample of {seen_digests[digest]}")
        seen_digests[digest] = name
        out_path = series_dir / f"{subject_id}.bin"
        tmp = out_path.with_suffix(".bin.part")
        tmp.write_bytes(payload)
        tmp.replace(out_path)

        on_lattice = sum(n for v, n in counts.items() if lattice_on(v))
        lattice_on_total += on_lattice
        global_values.update(counts)
        global_deltas.update(deltas)
        total_values += count
        total_bytes += len(payload)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": out_path.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": count,
            "role": "primary",
            "natural_record_kind": NATURAL_RECORD_KIND,
            "sample_rank": 1,
            "sample_shape": [count],
            "sample_axes": ["beat"],
            "unit": "ms",
            "subject_id": subject_id,
            "source_file": name,
            "source_sha256": sums[name],
            "source_size_bytes": len(data),
            "sha256": digest,
            "minimum": min(values),
            "maximum": max(values),
            "median": int(statistics.median_low(values)),
            "distinct_values": distinct,
            "zero_delta_fraction": round(deltas.get(0, 0) / (count - 1), 6),
            "delta_entropy_bits": round(entropy_bits(deltas), 4),
            "value_entropy_bits": round(entropy_bits(counts), 4),
            "lattice_fraction": round(on_lattice / count, 6),
        })

    if source_bytes != EXPECTED_SOURCE_BYTES:
        raise SystemExit(f"source bytes {source_bytes} != pinned {EXPECTED_SOURCE_BYTES}")
    if EXPECTED_PRIMARY_VALUES is not None and total_values != EXPECTED_PRIMARY_VALUES:
        raise SystemExit(f"primary values {total_values} != pinned {EXPECTED_PRIMARY_VALUES}")
    if EXPECTED_PRIMARY_BYTES is not None and total_bytes != EXPECTED_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total_bytes} != pinned {EXPECTED_PRIMARY_BYTES}")

    tmp_index = index_path.with_suffix(".jsonl.part")
    with tmp_index.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    tmp_index.replace(index_path)

    distinct_sorted = sorted(global_values)
    steps = Counter(b - a for a, b in zip(distinct_sorted, distinct_sorted[1:]))
    in_band = [v for v in distinct_sorted if 250 <= v <= 2000]
    band_steps = Counter(b - a for a, b in zip(in_band, in_band[1:]))
    residuals = Counter()
    for value, n in global_values.items():
        r = value - LATTICE_STEP_MS * round(value / LATTICE_STEP_MS)
        residuals[f"{round(r * 4) / 4:+.2f}"] += n
    lattice_fracs = sorted(float(row["lattice_fraction"]) for row in rows)
    dent = sorted(float(row["delta_entropy_bits"]) for row in rows)
    medians = [int(row["median"]) for row in rows]
    counts_per_sample = sorted(int(row["value_count"]) for row in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "primary_values": total_values,
        "primary_bytes": total_bytes,
        "source_bytes": source_bytes,
        "skipped_source_duplicates": skipped_duplicates,
        "values_per_sample_min_median_max": [
            counts_per_sample[0], int(statistics.median_low(counts_per_sample)), counts_per_sample[-1]
        ],
        "global_minimum": distinct_sorted[0],
        "global_maximum": distinct_sorted[-1],
        "global_distinct_values": len(distinct_sorted),
        "distinct_values_per_sample_min_median_max": [
            min(int(r["distinct_values"]) for r in rows),
            int(statistics.median_low([int(r["distinct_values"]) for r in rows])),
            max(int(r["distinct_values"]) for r in rows),
        ],
        "values_below_250_ms": sum(n for v, n in global_values.items() if v < 250),
        "values_above_2000_ms": sum(n for v, n in global_values.items() if v > 2000),
        "values_above_3000_ms": sum(n for v, n in global_values.items() if v > 3000),
        "global_value_entropy_bits": round(entropy_bits(global_values), 4),
        "global_delta_entropy_bits": round(entropy_bits(global_deltas), 4),
        "delta_entropy_bits_per_sample_min_median_max": [dent[0], dent[len(dent) // 2], dent[-1]],
        "lattice_step_ms": LATTICE_STEP_MS,
        "lattice_fraction_overall": round(lattice_on_total / total_values, 6),
        "lattice_fraction_per_sample_min_median_max": [
            lattice_fracs[0], lattice_fracs[len(lattice_fracs) // 2], lattice_fracs[-1]
        ],
        "lattice_residual_ms_histogram_quarter_bins": dict(sorted(residuals.items(), key=lambda kv: float(kv[0]))),
        "distinct_value_step_histogram_250_2000ms": dict(sorted(band_steps.items())),
        "distinct_value_step_histogram_all": dict(sorted(steps.items())[:20]),
        "samples_with_median_below_600_ms": sum(1 for m in medians if m < 600),
        "samples_with_median_at_least_600_ms": sum(1 for m in medians if m >= 600),
        "top_deltas": [[d, n] for d, n in global_deltas.most_common(15)],
    }
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if not k.startswith(("lattice_residual", "distinct_value_step_histogram_all"))}))
    print(f"wrote {len(rows)} samples, {total_values} values, {total_bytes} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
