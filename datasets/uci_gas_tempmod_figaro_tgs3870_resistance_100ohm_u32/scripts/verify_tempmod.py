#!/usr/bin/env python3
"""Independent verifier for uci_gas_tempmod_figaro_tgs3870_resistance_100ohm_u32.

Re-derives every sample from the pinned download with a different parse path
(csv module + decimal.Decimal, reading the inner zip straight out of the outer
zip rather than from build's extracted copy) and compares it value-by-value
with the stored little-endian uint32 sample files. Also checks the index,
the manifest totals, stored-dtype min/max, sha256 and non-degeneracy.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import decimal
import hashlib
import io
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "uci_gas_tempmod_figaro_tgs3870_resistance_100ohm_u32"
SERIES_ID = "tgs3870_resistance_100ohm_u32"
EXPECTED_ZIP_BYTES = 183_298_753
DAY_RE = re.compile(r"(\d{8}_\d{6})\.csv")
MIN_ROWS = 200_000  # 25 h at 3.5 Hz is ~315,000 rows; far fewer means truncation
MIN_DISTINCT = 1_000
MAX_MODAL_FRACTION = 0.5


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def to_units(cell: str, where: str) -> int:
    try:
        d = decimal.Decimal(cell)
    except decimal.InvalidOperation:
        fail(f"{where}: unparsable cell {cell!r}")
    t = d.as_tuple()
    if not d.is_finite() or t.sign != 0 or t.exponent != -4 or cell != cell.strip() or "e" in cell.lower():
        fail(f"{where}: cell {cell!r} is not a non-negative 4-decimal number")
    v = int(d.scaleb(4))
    if not (0 < v <= 0xFFFFFFFF):
        fail(f"{where}: value {v} outside (0, 2^32)")
    return v


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    zip_path = Path(args.zip)

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id mismatch")
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    pinned_sha = manifest["resources"][0].get("sha256", "")

    if zip_path.stat().st_size != EXPECTED_ZIP_BYTES:
        fail("download size mismatch")
    if pinned_sha:
        h = hashlib.sha256()
        with zip_path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != pinned_sha:
            fail("download sha256 does not match manifest pin")
    else:
        print("WARNING: manifest resource sha256 not pinned yet")

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key = {}
    for row in rows:
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            fail(f"index row identity mismatch: {row['sample_path']}")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 32, "little", 4):
            fail(f"index row dtype mismatch: {row['sample_path']}")
        key = (row["measurement_day"], row["sensor_column"])
        if key in by_key:
            fail(f"duplicate index key {key}")
        by_key[key] = row

    outer = zipfile.ZipFile(zip_path)
    inner_members = [i for i in outer.infolist() if i.filename.lower().endswith(".zip")]
    if len(inner_members) != 1:
        fail("outer zip must hold exactly one inner zip")
    inner = zipfile.ZipFile(io.BytesIO(outer.read(inner_members[0])))
    days = []
    for info in inner.infolist():
        m = DAY_RE.fullmatch(info.filename.rsplit("/", 1)[-1])
        if m and not info.filename.startswith("__MACOSX/"):
            days.append((m.group(1), info))
    days.sort()
    if len(days) != 13:
        fail(f"expected 13 day CSVs, found {len(days)}")

    seen = set()
    total_values = 0
    total_bytes = 0
    for day, info in days:
        text = io.TextIOWrapper(inner.open(info), encoding="latin-1", newline="")
        reader = csv.reader(text)
        header = [h.strip() for h in next(reader)]
        if len(header) != 20:
            fail(f"{day}: header has {len(header)} columns")
        r_cols = [header.index(f"R{k} (MOhm)") for k in range(1, 8)]
        if r_cols != list(range(6, 13)) or header[13] != "R8 (MOhm)" or header[19] != "R14 (MOhm)":
            fail(f"{day}: unexpected R column positions")
        derived = [array.array("I") for _ in range(7)]
        nrows = 0
        for rec in reader:
            if not rec or all(not c.strip() for c in rec):
                continue
            if len(rec) != 20:
                fail(f"{day}: row {nrows + 2} has {len(rec)} fields")
            for k, c in enumerate(r_cols):
                derived[k].append(to_units(rec[c], f"{day} row {nrows + 2} R{k + 1}"))
            nrows += 1
        if nrows < MIN_ROWS:
            fail(f"{day}: only {nrows} rows")
        for k in range(7):
            key = (day, f"R{k + 1} (MOhm)")
            row = by_key.get(key)
            if row is None:
                fail(f"missing sample for {key}")
            seen.add(key)
            path = data_root / row["sample_path"]
            raw = path.read_bytes()
            if len(raw) != row["sample_size_bytes"] or len(raw) != 4 * row["value_count"]:
                fail(f"{path}: size mismatch")
            if hashlib.sha256(raw).hexdigest() != row["sha256"]:
                fail(f"{path}: sha256 mismatch")
            stored = array.array("I")
            stored.frombytes(raw)
            if sys.byteorder == "big":
                stored.byteswap()
            if stored != derived[k]:
                fail(f"{path}: stored values differ from independent re-derivation")
            if row["value_count"] != nrows:
                fail(f"{path}: value_count {row['value_count']} != rows {nrows}")
            vmin, vmax = min(stored), max(stored)
            if (vmin, vmax) != (row["min"], row["max"]):
                fail(f"{path}: index min/max mismatch")
            counts = collections.Counter(stored)
            if vmin == vmax or len(counts) < MIN_DISTINCT:
                fail(f"{path}: degenerate series ({len(counts)} distinct values)")
            modal = counts.most_common(1)[0][1] / len(stored)
            if modal > MAX_MODAL_FRACTION:
                fail(f"{path}: modal fraction {modal:.3f} too high")
            if vmax <= 65535:
                print(f"note: {path.name} never exceeds 16 bits (max {vmax})")
            total_values += len(stored)
            total_bytes += len(raw)
        print(f"verified day={day} rows={nrows}")

    if seen != set(by_key):
        fail(f"index has samples not re-derived: {sorted(set(by_key) - seen)[:5]}")
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.iterdir())
    if len(on_disk) != len(rows):
        fail(f"{len(on_disk)} files on disk vs {len(rows)} index rows")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(
            f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {len(rows)}/{total_bytes}"
        )
    if len(rows) < 20 or total_values < 10_000:
        fail("below floor")
    print(f"verify_summary samples={len(rows)} values={total_values} bytes={total_bytes} status=ok")


if __name__ == "__main__":
    main()
