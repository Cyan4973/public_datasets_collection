#!/usr/bin/env python3
"""Build OpenIPF declared attempt loads as exact little-endian IEEE binary16.

Pass 1 classifies every meet (Federation, Date, MeetName) by the share of its
non-empty Squat/Bench/Deadlift 1-3 cells that are multiples of 0.5 kg and keeps
only kg-recorded meets (share >= 1/2). Pass 2 walks the CSV again in file order
and, for each kept row and emitted lift, drops the lifter-lift entry if any of
its 1-3 cells is off the 0.25 kg grid, skips empty and zero cells, encodes
each remaining value with struct '<e' and asserts that the binary16 value equals
the Decimal source exactly. One sample = one federation's values for one lift,
in CSV row order (attempt 1, 2, 3 within a row).

Pure standard library. Names and all text columns are never emitted.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import re
import statistics
import struct
import sys
import zipfile
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from openipf_schema import (  # noqa: E402
    ALL_LIFTS,
    ATTEMPT_CELL_RE,
    DATASET_ID,
    DATE_RE,
    EMITTED_LIFTS,
    EXPECTED_HEADER,
    KG_MEET_MIN_SHARE_DEN,
    KG_MEET_MIN_SHARE_NUM,
    LIFT_COLUMNS,
    MIN_SAMPLE_VALUES,
    SERIES_ID,
)

HALF = Decimal("0.5")
QUARTER = Decimal("0.25")
ZERO = Decimal(0)


@contextmanager
def open_rows(zip_path: Path | None, csv_member: str | None, csv_path: Path | None):
    if csv_path is not None:
        with csv_path.open(encoding="utf-8", newline="") as fh:
            yield csv.DictReader(fh)
        return
    assert zip_path is not None and csv_member is not None
    with zipfile.ZipFile(zip_path) as zf, zf.open(csv_member) as raw:
        yield csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))


def check_header(reader: csv.DictReader) -> None:
    if reader.fieldnames != EXPECTED_HEADER:
        raise SystemExit(f"FATAL: unexpected CSV header {reader.fieldnames}")


def parse_cell(text: str, where: str) -> Decimal:
    if not ATTEMPT_CELL_RE.fullmatch(text):
        raise SystemExit(f"FATAL: malformed attempt cell {text!r} at {where}")
    return Decimal(text)


def slugify(federation: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", federation).strip("-").lower()
    if not slug:
        raise SystemExit(f"FATAL: federation {federation!r} has an empty slug")
    return slug


def decile(share: float) -> str:
    lo = min(int(share * 10), 9)
    return f"[{lo / 10:.1f},{(lo + 1) / 10:.1f}{']' if lo == 9 else ')'}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", type=Path)
    ap.add_argument("--snapshot-json", type=Path)
    ap.add_argument("--csv", type=Path, help="self-test: read a plain CSV instead of the zip")
    ap.add_argument("--samples-dir", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--min-sample-values", type=int, default=MIN_SAMPLE_VALUES)
    args = ap.parse_args()

    snapshot = {"snapshot": "selftest", "zip_sha256": "", "csv_member": None}
    if args.csv is None:
        snapshot = json.loads(args.snapshot_json.read_text(encoding="utf-8"))
        digest = hashlib.sha256()
        with args.zip.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() != snapshot["zip_sha256"]:
            raise SystemExit("FATAL: zip sha256 differs from snapshot.json; rerun download.sh")

    # ---------------- pass 1: meet classification ----------------
    meet_total: dict[tuple[str, str, str], int] = collections.Counter()
    meet_half: dict[tuple[str, str, str], int] = collections.Counter()
    meet_lift_cells: dict[tuple[str, str, str], dict[str, int]] = collections.defaultdict(collections.Counter)
    rows_total = 0
    with open_rows(args.zip, snapshot["csv_member"], args.csv) as reader:
        check_header(reader)
        for line, row in enumerate(reader, start=2):
            rows_total += 1
            if None in row or len(row) != len(EXPECTED_HEADER):
                raise SystemExit(f"FATAL: ragged CSV row at line {line}")
            fed = row["Federation"]
            if not fed or not DATE_RE.fullmatch(row["Date"]) or not row["MeetName"]:
                raise SystemExit(f"FATAL: missing Federation/Date/MeetName at line {line}")
            key = (fed, row["Date"], row["MeetName"])
            for lift in ALL_LIFTS:
                for col in LIFT_COLUMNS[lift]:
                    text = row[col]
                    if not text:
                        continue
                    value = parse_cell(text, f"line {line} {col}")
                    meet_total[key] += 1
                    meet_lift_cells[key][lift] += 1
                    if value % HALF == 0:
                        meet_half[key] += 1

    kg_meets: set[tuple[str, str, str]] = set()
    lb_meets: list[dict] = []
    share_hist: dict[str, dict[str, int]] = collections.defaultdict(lambda: {"meets": 0, "cells": 0})
    for key, total in meet_total.items():
        share = meet_half[key] / total
        bucket = share_hist[decile(share)]
        bucket["meets"] += 1
        bucket["cells"] += total
        if meet_half[key] * KG_MEET_MIN_SHARE_DEN >= total * KG_MEET_MIN_SHARE_NUM:
            kg_meets.add(key)
        else:
            lb_meets.append({"federation": key[0], "date": key[1], "meet": key[2], "cells": total, "half_kg_share": round(share, 4)})
    lb_by_fed = collections.Counter(m["federation"] for m in lb_meets)
    lb_cells_by_lift = collections.Counter()
    for m_key in meet_total:
        if m_key not in kg_meets:
            lb_cells_by_lift.update(meet_lift_cells[m_key])
    ambiguous = sum(1 for k, t in meet_total.items() if 0.30 <= meet_half[k] / t < 0.90)
    print(
        f"pass1 rows={rows_total} meets_with_attempts={len(meet_total)} kg_meets={len(kg_meets)} "
        f"lb_meets_dropped={len(lb_meets)} meets_share_0.30_to_0.90={ambiguous}"
    )
    print(f"pass1 lb_meets_by_federation={dict(sorted(lb_by_fed.items(), key=lambda kv: -kv[1]))}")
    print(f"pass1 lb_meet_cells_by_lift={dict(lb_cells_by_lift)}")

    # ---------------- pass 2: emission ----------------
    buffers: dict[str, dict[str, bytearray]] = {lift: {} for lift in EMITTED_LIFTS}
    fed_first_row: dict[str, int] = {}
    fed_rows: dict[str, int] = collections.Counter()
    drop = {lift: collections.Counter() for lift in EMITTED_LIFTS}
    with open_rows(args.zip, snapshot["csv_member"], args.csv) as reader:
        check_header(reader)
        for line, row in enumerate(reader, start=2):
            fed = row["Federation"]
            key = (fed, row["Date"], row["MeetName"])
            if key not in kg_meets:
                for lift in EMITTED_LIFTS:
                    drop[lift]["lb_meet_values"] += sum(1 for c in LIFT_COLUMNS[lift] if row[c])
                continue
            fed_first_row.setdefault(fed, line)
            fed_rows[fed] += 1
            for lift in EMITTED_LIFTS:
                cells = [row[c] for c in LIFT_COLUMNS[lift] if row[c]]
                if not cells:
                    continue
                values = [Decimal(c) for c in cells]
                off_grid = sum(1 for v in values if v % QUARTER != 0)
                if off_grid:
                    drop[lift]["off_quarter_entries"] += 1
                    drop[lift]["off_quarter_cells"] += off_grid
                    drop[lift]["off_quarter_entry_values"] += len(values)
                    continue
                out = buffers[lift].setdefault(fed, bytearray())
                for v in values:
                    if v == ZERO:
                        drop[lift]["zero_cells"] += 1
                        continue
                    packed = struct.pack("<e", float(v))
                    if Decimal(struct.unpack("<e", packed)[0]) != v:
                        raise SystemExit(f"FATAL: {v} (line {line}, {lift}) is not exactly representable in binary16")
                    out += packed

    # ---------------- write samples ----------------
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    rows_out = []
    series_stats = {}
    slugs: dict[str, str] = {}
    for fed in fed_first_row:
        slug = slugify(fed)
        if slug in slugs.values():
            raise SystemExit(f"FATAL: federation slug collision {slug!r}")
        slugs[fed] = slug
    # Remove output left by lifts that are no longer emitted.
    for lift in ALL_LIFTS:
        if lift in EMITTED_LIFTS:
            continue
        old_dir = args.samples_dir / SERIES_ID[lift]
        if old_dir.is_dir():
            for stale in old_dir.glob("*.bin"):
                stale.unlink()
            old_dir.rmdir()
    for lift in EMITTED_LIFTS:
        sid = SERIES_ID[lift]
        out_dir = args.samples_dir / sid
        out_dir.mkdir(parents=True, exist_ok=True)
        for stale in out_dir.glob("*.bin"):
            stale.unlink()
        counts = []
        small = {}
        neg_total = val_total = 0
        lo_all, hi_all = float("inf"), float("-inf")
        for fed in sorted(buffers[lift], key=lambda f: fed_first_row[f]):
            data = bytes(buffers[lift][fed])
            n = len(data) // 2
            if n < args.min_sample_values:
                small[fed] = n
                continue
            vals = struct.unpack(f"<{n}e", data)
            neg = sum(1 for v in vals if v < 0)
            lo, hi = min(vals), max(vals)
            path = out_dir / f"{slugs[fed]}.bin"
            path.write_bytes(data)
            rows_out.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "sample_path": str(path.relative_to(args.data_root)),
                    "numeric_kind": "float",
                    "bit_width": 16,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 2,
                    "sample_size_bytes": len(data),
                    "value_count": n,
                    "federation": fed,
                    "lift": lift,
                    "first_csv_line": fed_first_row[fed],
                    "kg_meet_rows": fed_rows[fed],
                    "negative_count": neg,
                    "min": lo,
                    "max": hi,
                    "distinct_values": len(set(vals)),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "snapshot": snapshot["snapshot"],
                }
            )
            counts.append(n)
            neg_total += neg
            val_total += n
            lo_all, hi_all = min(lo_all, lo), max(hi_all, hi)
        drop[lift]["small_federation_values"] = sum(small.values())
        series_stats[sid] = {
            "samples": len(counts),
            "values": val_total,
            "bytes": 2 * val_total,
            "median_values": statistics.median(counts) if counts else 0,
            "min_sample_values": min(counts) if counts else 0,
            "max_sample_values": max(counts) if counts else 0,
            "negative_share": round(neg_total / val_total, 6) if val_total else 0,
            "min": lo_all,
            "max": hi_all,
            "small_federations_dropped": small,
            "drops": dict(drop[lift]),
        }
        print(
            f"{sid}: samples={len(counts)} values={val_total} bytes={2 * val_total} "
            f"median_values={series_stats[sid]['median_values']} range=[{lo_all},{hi_all}] "
            f"negative_share={series_stats[sid]['negative_share']} small_feds_dropped={len(small)} drops={dict(drop[lift])}"
        )

    with args.index.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "snapshot": snapshot,
        "rows_total": rows_total,
        "meets_with_attempts": len(meet_total),
        "kg_meets": len(kg_meets),
        "lb_meets_dropped": len(lb_meets),
        "lb_meets_by_federation": dict(lb_by_fed),
        "lb_meet_cells_by_lift": dict(lb_cells_by_lift),
        "meet_half_kg_share_histogram": dict(sorted(share_hist.items())),
        "lb_meets": sorted(lb_meets, key=lambda m: (m["federation"], m["date"])),
        "series": series_stats,
        "total_samples": len(rows_out),
        "total_values": sum(r["value_count"] for r in rows_out),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows_out),
    }
    args.stats.write_text(json.dumps(stats, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"total samples={stats['total_samples']} values={stats['total_values']} bytes={stats['total_bytes']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
