#!/usr/bin/env python3
"""Build the Tappy keystroke hold-time uint16 samples from the local ZIP only.

For each 'Tappy Data/<KEY>_<YYMM>.txt' member of Archived-Data.zip (sorted
by member name), parse lines strictly (tappy_common.parse_member), keep the
HoldTime column as an integer count of 0.1 ms, and, if the member has at
least MIN_VALID_KEYSTROKES valid holds, write them in file order as one
little-endian uint16 sample. Members are never concatenated or split.
Latency, flight, hand, direction, date and time columns are not emitted;
Archived-users.zip (demographics / diagnosis) is never downloaded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import zipfile
from array import array
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tappy_common import (  # noqa: E402
    DATASET_ID,
    EXPECTED_PRIMARY_VALUES,
    EXPECTED_SAMPLES,
    MAX_MODE_FRACTION,
    MEMBER_RE,
    MIN_CHANGE_FRACTION,
    MIN_DISTINCT,
    MIN_VALID_KEYSTROKES,
    NATURAL_RECORD_KIND,
    SERIES_ID,
    ZIP_FILE_MEMBERS,
    ZIP_NAME,
    ZIP_SHA256,
    ZIP_SIZE,
    entropy_bits,
    lattice_class,
    parse_member,
    sha256_file,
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

    zip_path = download_dir / ZIP_NAME
    if not zip_path.is_file() or zip_path.stat().st_size != ZIP_SIZE:
        raise SystemExit(f"{zip_path} missing or wrong size; run download.sh")
    if sha256_file(zip_path) != ZIP_SHA256:
        raise SystemExit(f"{zip_path} sha256 mismatch; re-run download.sh")

    if samples_root.exists():
        for stale in samples_root.rglob("*.bin"):
            stale.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, object]] = []
    skipped_small: list[dict[str, object]] = []
    skipped_coarse: list[dict[str, object]] = []
    drops_total: Counter = Counter()
    drops_emitted: Counter = Counter()
    global_values: Counter = Counter()
    lattice_files: Counter = Counter()
    lattice_values: Counter = Counter()
    seen_digests: dict[str, str] = {}
    total_values = 0
    total_bytes = 0
    lines_total_emitted = 0

    with zipfile.ZipFile(zip_path) as zf:
        members = [i for i in zf.infolist() if not i.is_dir()]
        if len(members) != ZIP_FILE_MEMBERS:
            raise SystemExit(f"expected {ZIP_FILE_MEMBERS} file members, found {len(members)}")
        members.sort(key=lambda i: i.filename)
        for info in members:
            m = MEMBER_RE.match(info.filename)
            if m is None:
                raise SystemExit(f"unexpected member name {info.filename!r}")
            user_key, yymm = m.group(1), m.group(2)
            stem = f"{user_key}_{yymm}"
            data = zf.read(info)  # zipfile checks the CRC-32
            holds, drops = parse_member(data, user_key, yymm)
            drops_total.update(drops)
            if len(holds) < MIN_VALID_KEYSTROKES:
                skipped_small.append({"member": stem, "valid_keystrokes": len(holds), "uncompressed_bytes": info.file_size})
                continue
            count = len(holds)
            counts = Counter(holds)
            deltas = Counter(b - a for a, b in zip(holds, holds[1:]))
            changes = count - 1 - deltas.get(0, 0)
            distinct = len(counts)
            mode_value, mode_count = counts.most_common(1)[0]
            if distinct < MIN_DISTINCT:
                # Coarse-timer member (e.g. 64 Hz / 15.625 ms PC clock): too few
                # distinct holds to be a useful sample; skipped, not failed.
                skipped_coarse.append({"member": stem, "valid_keystrokes": count, "distinct_values": distinct,
                                       "uncompressed_bytes": info.file_size})
                continue
            if (
                changes < MIN_CHANGE_FRACTION * (count - 1)
                or mode_count > MAX_MODE_FRACTION * count
            ):
                raise SystemExit(f"{stem}: degenerate hold series (n={count} distinct={distinct} changes={changes} mode={mode_count})")
            packed = array("H", holds)
            if sys.byteorder != "little":
                packed.byteswap()
            payload = packed.tobytes()
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen_digests:
                raise SystemExit(f"{stem}: duplicate sample of {seen_digests[digest]}")
            seen_digests[digest] = stem
            out_path = series_dir / f"{stem}.bin"
            tmp = out_path.with_suffix(".bin.part")
            tmp.write_bytes(payload)
            tmp.replace(out_path)

            label, fracs = lattice_class(counts)
            lattice_files[label] += 1
            lattice_values[label] += count
            drops_emitted.update(drops)
            dropped_lines = sum(v for k, v in drops.items() if k != "empty_line")
            lines_total_emitted += count + dropped_lines
            global_values.update(counts)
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
                "sample_axes": ["keystroke"],
                "unit": "0.1 ms",
                "user_key": user_key,
                "yymm": yymm,
                "source_member": info.filename,
                "source_member_crc32": f"{info.CRC:08x}",
                "source_member_bytes": info.file_size,
                "dropped_lines": dropped_lines,
                "drop_reasons": dict(sorted((k, v) for k, v in drops.items() if k != "empty_line")),
                "sha256": digest,
                "minimum": min(holds),
                "maximum": max(holds),
                "median": int(statistics.median_low(holds)),
                "distinct_values": distinct,
                "mode_value": mode_value,
                "mode_fraction": round(mode_count / count, 6),
                "zero_delta_fraction": round(deltas.get(0, 0) / (count - 1), 6),
                "value_entropy_bits": round(entropy_bits(counts), 4),
                "delta_entropy_bits": round(entropy_bits(deltas), 4),
                "timer_lattice": label,
                "lattice_fractions": fracs,
            })

    if not rows:
        raise SystemExit("no samples emitted")
    if EXPECTED_SAMPLES is not None and len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"samples {len(rows)} != pinned {EXPECTED_SAMPLES}")
    if EXPECTED_PRIMARY_VALUES is not None and total_values != EXPECTED_PRIMARY_VALUES:
        raise SystemExit(f"primary values {total_values} != pinned {EXPECTED_PRIMARY_VALUES}")

    tmp_index = index_path.with_suffix(".jsonl.part")
    with tmp_index.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    tmp_index.replace(index_path)

    vcounts = sorted(int(r["value_count"]) for r in rows)
    medians = sorted(int(r["median"]) for r in rows)
    distinct_sorted = sorted(global_values)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "distinct_users": len({r["user_key"] for r in rows}),
        "primary_values": total_values,
        "primary_bytes": total_bytes,
        "members_total": ZIP_FILE_MEMBERS,
        "members_skipped_below_min_keystrokes": len(skipped_small),
        "members_skipped_below_min_distinct": len(skipped_coarse),
        "skipped_members_below_min_distinct": skipped_coarse,
        "values_per_sample_min_median_max": [vcounts[0], int(statistics.median_low(vcounts)), vcounts[-1]],
        "per_sample_median_hold_min_median_max": [medians[0], int(statistics.median_low(medians)), medians[-1]],
        "global_minimum": distinct_sorted[0],
        "global_maximum": distinct_sorted[-1],
        "global_distinct_values": len(distinct_sorted),
        "global_value_entropy_bits": round(entropy_bits(global_values), 4),
        "top_values": [[v, n] for v, n in global_values.most_common(15)],
        "values_above_1000ms": sum(n for v, n in global_values.items() if v > 10000),
        "drop_reasons_all_members": dict(sorted(drops_total.items())),
        "drop_reasons_emitted_members": dict(sorted(drops_emitted.items())),
        "dropped_line_fraction_emitted_members": round(
            sum(v for k, v in drops_emitted.items() if k != "empty_line") / lines_total_emitted, 6
        ),
        "timer_lattice_files": dict(sorted(lattice_files.items())),
        "timer_lattice_values": dict(sorted(lattice_values.items())),
        "skipped_members": skipped_small,
    }
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "skipped_members"}))
    print(f"wrote {len(rows)} samples, {total_values} values, {total_bytes} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
