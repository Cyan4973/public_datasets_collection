#!/usr/bin/env python3
"""Build uint8 frost-depth samples from the downloaded monthly archives (local only).

Usage: build_frost.py <data_root> <plan.tsv>

One sample per distinct daily grid: samples/<id>/frost_depth_cm_u8/frost_depth_cm_YYYYMMDD.bin
(566,364 bytes = 866 rows x 654 columns, rows in file order). Parsing rules are
in frost_grid.py.

Grids are processed in ascending date order. A grid whose decoded uint8 bytes
have the same sha256 as a grid already emitted (an exact byte-identical repeat,
e.g. every frost-free day after the first) gets no sample and no index row; it
is listed in ingest_stats.json under skipped_exact_duplicates with the date it
repeats. The first occurrence is kept. No other content-based selection.
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frost_grid as fg  # noqa: E402

DATASET_ID = "dwd_cdc_grids_germany_daily_frost_depth_cm_u8"
SERIES_ID = "frost_depth_cm_u8"


def main() -> int:
    data_root = Path(sys.argv[1])
    plan = Path(sys.argv[2])
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    names = sorted(l.split("\t")[0] for l in plan.read_text(encoding="utf-8").splitlines()[1:] if l.strip())
    rows = []
    per_grid = []
    total_hist: Counter[int] = Counter()
    all_hist: Counter[int] = Counter()  # pre-dedup, all 1,007 calendar grids
    all_count = 0
    all_frost_free = 0
    first_by_sha: dict[str, str] = {}
    skipped: list[dict] = []
    last_date = ""
    mask_ref = None
    mask_changes = 0
    for name in names:
        m = fg.ARCHIVE_RE.match(name)
        if not m:
            sys.exit(f"unexpected archive name {name}")
        year, month = int(m.group(1)), int(m.group(2))
        for date, member, member_size, grid in fg.iter_archive(str(dl / "archives" / name), year, month):
            if date <= last_date:
                sys.exit(f"grids not in ascending date order: {date} after {last_date}")
            last_date = date
            iso = f"{date[:4]}-{date[4:6]}-{date[6:]}"
            hist = Counter(grid)
            all_hist.update(hist)
            all_count += 1
            if len(hist) <= 2 and set(hist) <= {0, fg.NODATA_U8}:
                all_frost_free += 1
            sha = hashlib.sha256(grid).hexdigest()
            if sha in first_by_sha:
                skipped.append({"date": iso, "duplicate_of_date": first_by_sha[sha], "sha256": sha})
                continue
            first_by_sha[sha] = iso
            total_hist.update(hist)
            mask = bytes(1 if v == fg.NODATA_U8 else 0 for v in grid[:: 97])  # cheap mask fingerprint
            if mask_ref is None:
                mask_ref = mask
            elif mask != mask_ref:
                mask_changes += 1
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/frost_depth_cm_{date}.bin"
            (data_root / rel).write_bytes(grid)
            nodata = hist.get(fg.NODATA_U8, 0)
            valid = fg.CELLS - nodata
            zeros = hist.get(0, 0)
            top_value, top_count = hist.most_common(1)[0]
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(grid),
                "value_count": len(grid),
                "sample_shape": [fg.NROWS, fg.NCOLS],
                "date": iso,
                "source_archive": name,
                "source_member": member,
                "source_member_bytes": member_size,
                "min": min(grid),
                "max": max(grid),
                "max_frost_depth_cm": max((v for v in hist if v != fg.NODATA_U8), default=None),
                "nodata_255_count": nodata,
                "zero_cm_count": zeros,
                "frozen_cell_share_of_valid": round((valid - zeros) / valid, 6) if valid else None,
                "top_value": top_value,
                "top_value_share": round(top_count / fg.CELLS, 6),
                "distinct_values": len(hist),
                "sha256": sha,
            }
            rows.append(row)
            per_grid.append((date, row["top_value"], row["top_value_share"], row["distinct_values"], row["max_frost_depth_cm"]))
        print(f"built {name}: total_samples={len(rows)}", flush=True)

    rows.sort(key=lambda r: r["date"])
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    frost_free = sum(1 for r in rows if r["max_frost_depth_cm"] in (None, 0))
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "archives": len(names),
        "dedup_rule": "exact byte-identical decoded grids (same sha256) dropped in ascending date order; first occurrence kept",
        "pre_dedup": {
            "calendar_grids": all_count,
            "total_size_bytes": all_count * fg.CELLS,
            "grids_frost_free_only_0_and_255": all_frost_free,
            "nodata_share_overall": round(all_hist.get(fg.NODATA_U8, 0) / (fg.CELLS * all_count), 6),
            "zero_share_overall": round(all_hist.get(0, 0) / (fg.CELLS * all_count), 6),
        },
        "skipped_exact_duplicates_count": len(skipped),
        "skipped_exact_duplicates": skipped,
        "sample_count": len(rows),
        "sample_count_january": sum(1 for r in rows if r["date"][5:7] == "01"),
        "sample_count_february": sum(1 for r in rows if r["date"][5:7] == "02"),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "value_histogram": {str(k): v for k, v in sorted(total_hist.items())},
        "nodata_share_overall": round(total_hist.get(fg.NODATA_U8, 0) / (fg.CELLS * len(rows)), 6),
        "zero_share_overall": round(total_hist.get(0, 0) / (fg.CELLS * len(rows)), 6),
        "grids_frost_free_only_0_and_255": frost_free,
        "grids_with_top_value_share_ge_0_80": sum(1 for r in rows if r["top_value_share"] >= 0.80),
        "max_top_value_share": max(r["top_value_share"] for r in rows),
        "nodata_mask_fingerprint_changes": mask_changes,
        "per_grid": [
            {"date": d, "top_value": tv, "top_value_share": ts, "distinct_values": dv, "max_cm": mx}
            for d, tv, ts, dv, mx in sorted(per_grid)
        ],
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(
        f"calendar_grids={all_count} skipped_exact_duplicates={len(skipped)} "
        f"samples={stats['sample_count']} bytes={stats['total_size_bytes']} "
        f"nodata_share={stats['nodata_share_overall']} zero_share={stats['zero_share_overall']} "
        f"frost_free_grids={frost_free} max_top_value_share={stats['max_top_value_share']} "
        f"mask_changes={mask_changes}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
