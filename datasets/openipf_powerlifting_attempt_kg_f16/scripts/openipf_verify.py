#!/usr/bin/env python3
"""Independent verification of the OpenIPF binary16 attempt samples.

Re-derives every sample from the pinned zip with a separate code path
(positional csv.reader, integer hundredths arithmetic for the 0.5/0.25 kg
grids, its own meet classification), asserts the exact '<e' round-trip
against the Decimal source for every value, and byte-compares each sample.
Also checks the index rows, manifest counts, and rejects constant or
degenerate samples/series.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import struct
import sys
import tomllib
import zipfile
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from openipf_schema import (  # noqa: E402
    ALL_LIFTS,
    ATTEMPT_CELL_RE,
    DATASET_ID,
    EMITTED_LIFTS,
    EXPECTED_HEADER,
    LIFT_COLUMNS,
    MIN_SAMPLE_VALUES,
    SERIES_ID,
)


def hundredths(text: str) -> int:
    """'-102.05' -> -10205 using integer arithmetic only."""
    if not ATTEMPT_CELL_RE.fullmatch(text):
        raise SystemExit(f"verify FATAL: malformed cell {text!r}")
    neg = text.startswith("-")
    body = text[1:] if neg else text
    whole, _, frac = body.partition(".")
    h = int(whole) * 100 + int((frac + "00")[:2])
    return -h if neg else h


def fail(msg: str) -> None:
    print(f"verify FATAL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", type=Path)
    ap.add_argument("--snapshot-json", type=Path)
    ap.add_argument("--csv", type=Path, help="self-test: plain CSV input")
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--min-sample-values", type=int, default=MIN_SAMPLE_VALUES)
    ap.add_argument("--min-series-distinct", type=int, default=100, help="lower only for synthetic self-tests")
    args = ap.parse_args()

    if args.csv is not None:
        handle = args.csv.open(encoding="utf-8", newline="")
        snapshot_name = "selftest"
        reopen = lambda: args.csv.open(encoding="utf-8", newline="")  # noqa: E731
    else:
        snap = json.loads(args.snapshot_json.read_text(encoding="utf-8"))
        h = hashlib.sha256()
        with args.zip.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        if h.hexdigest() != snap["zip_sha256"] or args.zip.stat().st_size != snap["zip_bytes"]:
            fail("zip does not match snapshot.json (size/sha256)")
        snapshot_name = snap["snapshot"]
        member = snap["csv_member"]

        def reopen():
            zf = zipfile.ZipFile(args.zip)
            return io.TextIOWrapper(zf.open(member), encoding="utf-8", newline="")

        handle = reopen()

    # Pass 1: meet classification (positional csv.reader, integer hundredths).
    with handle:
        reader = csv.reader(handle)
        header = next(reader)
        if header != EXPECTED_HEADER:
            fail(f"header mismatch {header}")
        pos = {name: i for i, name in enumerate(header)}
        i_fed, i_date, i_meet = pos["Federation"], pos["Date"], pos["MeetName"]
        lift_pos = {lift: [pos[c] for c in LIFT_COLUMNS[lift]] for lift in ALL_LIFTS}
        all_pos = [p for lift in ALL_LIFTS for p in lift_pos[lift]]
        meet_cells = collections.Counter()
        meet_on_half = collections.Counter()
        for row in reader:
            if len(row) != len(header):
                fail("ragged row")
            key = (row[i_fed], row[i_date], row[i_meet])
            for p in all_pos:
                if row[p]:
                    meet_cells[key] += 1
                    if hundredths(row[p]) % 50 == 0:
                        meet_on_half[key] += 1
    kg = {k for k, n in meet_cells.items() if 2 * meet_on_half[k] >= n}

    # Pass 2: independent re-derivation of every emitted value.
    expected: dict[str, dict[str, list[int]]] = {lift: collections.defaultdict(list) for lift in EMITTED_LIFTS}
    fed_order: dict[str, int] = {}
    roundtrips = 0
    with reopen() as handle2:
        reader = csv.reader(handle2)
        if next(reader) != EXPECTED_HEADER:
            fail("header mismatch on pass 2")
        for n, row in enumerate(reader):
            key = (row[i_fed], row[i_date], row[i_meet])
            if key not in kg:
                continue
            fed_order.setdefault(key[0], n)
            for lift in EMITTED_LIFTS:
                cells = [row[p] for p in lift_pos[lift] if row[p]]
                if not cells:
                    continue
                hs = [hundredths(c) for c in cells]
                if any(x % 25 for x in hs):
                    continue
                for c, x in zip(cells, hs):
                    if x == 0:
                        continue
                    quarters = x // 25
                    half_bits = struct.unpack("<H", struct.pack("<e", quarters / 4))[0]
                    back = struct.unpack("<e", struct.pack("<H", half_bits))[0]
                    if back * 4 != quarters or Decimal(back) != Decimal(c):
                        fail(f"binary16 round-trip mismatch for {c!r} ({lift})")
                    roundtrips += 1
                    expected[lift][key[0]].append(half_bits)

    index_rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {}
    for row in index_rows:
        if row["dataset_id"] != DATASET_ID or row["numeric_kind"] != "float" or row["bit_width"] != 16:
            fail(f"bad index row {row['sample_path']}")
        if row.get("float_format") != "ieee754" or row["endianness"] != "little" or row["element_size_bytes"] != 2:
            fail(f"bad format fields in {row['sample_path']}")
        by_path[row["sample_path"]] = row

    totals = {}
    seen_paths = set()
    for lift in EMITTED_LIFTS:
        sid = SERIES_ID[lift]
        samples = bytes_total = 0
        all_values = collections.Counter()
        for fed in sorted(expected[lift], key=lambda f: fed_order[f]):
            bits = expected[lift][fed]
            if len(bits) < args.min_sample_values:
                continue
            data = struct.pack(f"<{len(bits)}H", *bits)
            rows = [r for r in index_rows if r["series_id"] == sid and r["federation"] == fed]
            if len(rows) != 1:
                fail(f"{sid}/{fed}: expected one index row, found {len(rows)}")
            row = rows[0]
            path = args.data_root / row["sample_path"]
            actual = path.read_bytes()
            if actual != data:
                fail(f"{row['sample_path']}: bytes differ from independent re-derivation")
            vals = struct.unpack(f"<{len(bits)}e", actual)
            if len(set(vals)) < 2:
                fail(f"{row['sample_path']}: constant sample")
            if (
                row["value_count"] != len(bits)
                or row["sample_size_bytes"] != len(actual)
                or row["sha256"] != hashlib.sha256(actual).hexdigest()
                or row["min"] != min(vals)
                or row["max"] != max(vals)
                or row["negative_count"] != sum(1 for v in vals if v < 0)
                or row["snapshot"] != snapshot_name
            ):
                fail(f"{row['sample_path']}: index fields disagree with re-derived sample")
            seen_paths.add(row["sample_path"])
            all_values.update(vals)
            samples += 1
            bytes_total += len(actual)
        n_vals = sum(all_values.values())
        if samples == 0:
            fail(f"{sid}: no samples")
        neg_share = sum(c for v, c in all_values.items() if v < 0) / n_vals
        top_share = all_values.most_common(1)[0][1] / n_vals
        if len(all_values) < args.min_series_distinct or not (0.01 < neg_share < 0.6) or top_share > 0.5:
            fail(f"{sid}: degenerate series distinct={len(all_values)} neg_share={neg_share:.4f} top_share={top_share:.4f}")
        totals[sid] = (samples, bytes_total)
        print(
            f"{sid}: verified samples={samples} values={n_vals} bytes={bytes_total} distinct={len(all_values)} "
            f"negative_share={neg_share:.4f} top_value_share={top_share:.4f} range=[{min(all_values)},{max(all_values)}]"
        )

    extra = set(by_path) - seen_paths
    if extra:
        fail(f"index rows without an independently derived sample: {sorted(extra)[:5]}")
    for sid in {r["series_id"] for r in index_rows}:
        if sid not in totals:
            fail(f"unexpected series in index: {sid}")
    samples_root = args.data_root / "samples" / DATASET_ID
    on_disk = {str(p.relative_to(args.data_root)) for p in samples_root.rglob("*") if p.is_file()}
    orphans = on_disk - seen_paths
    if orphans:
        fail(f"files under samples/ not backed by a verified index row: {sorted(orphans)[:5]}")

    if args.manifest is not None:
        manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
        declared = {s["id"]: s for s in manifest["series"]}
        if set(declared) != set(totals):
            fail(f"manifest series {sorted(declared)} != built series {sorted(totals)}")
        for sid, (samples, nbytes) in totals.items():
            s = declared[sid]
            if s.get("float_format") != "ieee754" or s.get("bit_width") != 16 or s.get("numeric_kind") != "float":
                fail(f"manifest {sid}: must declare float / 16 / ieee754")
            if s["sample_count"] != samples or s["total_size_bytes"] != nbytes:
                fail(f"manifest {sid}: sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {samples}/{nbytes}")
    print(f"binary16_roundtrip_asserted={roundtrips} snapshot={snapshot_name}")
    print("verify ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
