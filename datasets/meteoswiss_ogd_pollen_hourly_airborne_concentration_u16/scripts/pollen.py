#!/usr/bin/env python3
"""Build MeteoSwiss OGD hourly pollen concentration samples (uint16 LE).

Rules
-----
* Input: downloads/<id>/hourly/ogd-pollen_<stn>_h_historical_2020-2029.csv for
  the 15 stations of plan.tsv (written by download.sh). Latin-1, ';'-separated,
  header station_abbr;reference_timestamp;<7 hourly parameters>. Columns are
  mapped by header NAME (the file order is betu, poac, alnu, cory, fagu, frax,
  quer; output order is the sorted parameter list below).
* Every row must have 9 fields, the file's own station abbreviation and a
  'dd.mm.yyyy HH:MM' timestamp strictly increasing over the file; any
  violation rejects the file (fatal).
* Window: 2023-01-01 00:00 .. 2025-12-31 23:00 (UTC reference timestamps).
  Rows outside it are dropped and counted (rows_outside_window); a future
  republication that appends 2026 rows leaves the output unchanged.
* Per parameter column: an empty cell is missing -> dropped and counted
  (missing_dropped); never imputed. Hours without a row are not inserted
  (hours_without_row). A negative integer cell ('-' + digits; one occurrence,
  PLU 2024-05-16 05:00 oak '-1', in the 2026-02-19 files) is a physically
  impossible sentinel -> dropped and counted (negative_dropped); more than 10
  such cells in a file is fatal. Any other non-empty cell must be ASCII digits
  and <= 65535, otherwise fatal. Values are hourly mean grains/m3, stored as uint16 LE in
  file (time) order.
* A published '0' is kept unchanged. It is a value, not a missing sentinel
  (missing = empty cell), but outside each taxon's season MeteoSwiss publishes
  0 under network-wide season gating, so most zeros are season-gated published
  values, not instrument-measured absence (see README). nonzero_count is
  recorded per sample.
* One sample per station x parameter: samples/<id>/<series>/<STN>_<param>.bin.
  A sample with < 1,000 values or a single distinct value is fatal.
"""
import array
import csv
import datetime as dt
import hashlib
import io
import json
import sys
from pathlib import Path

DATASET_ID = "meteoswiss_ogd_pollen_hourly_airborne_concentration_u16"
SERIES_ID = "pollen_hourly_grains_per_m3_u16"
PARAMS = {
    "kaalnuh0": ("Alnus", "alder"),
    "kabetuh0": ("Betula", "birch"),
    "kacoryh0": ("Corylus", "hazel"),
    "kafaguh0": ("Fagus", "beech"),
    "kafraxh0": ("Fraxinus", "ash"),
    "kaquerh0": ("Quercus", "oak"),
    "khpoach0": ("Poaceae", "grasses"),
}
WIN_START = dt.datetime(2023, 1, 1, 0, 0)
WIN_END = dt.datetime(2025, 12, 31, 23, 0)
WINDOW_HOURS = int((WIN_END - WIN_START).total_seconds() // 3600) + 1  # 26,304


def parse_file(path, stn):
    text = path.read_bytes().decode("latin-1")
    reader = csv.reader(io.StringIO(text), delimiter=";")
    header = next(reader)
    if sorted(header) != sorted(["station_abbr", "reference_timestamp", *PARAMS]):
        raise SystemExit(f"{path.name}: unexpected header {header}")
    col = {name: i for i, name in enumerate(header)}
    cols = {p: [] for p in PARAMS}
    missing = {p: 0 for p in PARAMS}
    negative = {p: 0 for p in PARAMS}
    prev = None
    rows_in = rows_out = 0
    first = last = None
    for lineno, row in enumerate(reader, start=2):
        if not row:
            continue
        if len(row) != len(header):
            raise SystemExit(f"{path.name}:{lineno}: {len(row)} fields")
        if row[col["station_abbr"]] != stn:
            raise SystemExit(f"{path.name}:{lineno}: station {row[col['station_abbr']]!r} != {stn}")
        ts = dt.datetime.strptime(row[col["reference_timestamp"]], "%d.%m.%Y %H:%M")
        if prev is not None and ts <= prev:
            raise SystemExit(f"{path.name}:{lineno}: timestamp {ts} not increasing")
        prev = ts
        if ts < WIN_START or ts > WIN_END:
            rows_out += 1
            continue
        rows_in += 1
        first = first or ts
        last = ts
        for p in PARAMS:
            cell = row[col[p]]
            if cell == "":
                missing[p] += 1
                continue
            if cell[:1] == "-" and cell[1:].isascii() and cell[1:].isdigit():
                negative[p] += 1
                continue
            if not (cell.isascii() and cell.isdigit()):
                raise SystemExit(f"{path.name}:{lineno}: {p} value {cell!r} is not a non-negative integer")
            v = int(cell)
            if v > 65535:
                raise SystemExit(f"{path.name}:{lineno}: {p} value {v} exceeds uint16")
            cols[p].append(v)
    if sum(negative.values()) > 10:
        raise SystemExit(f"{path.name}: {sum(negative.values())} negative cells (> 10), refusing")
    meta = dict(rows_in_window=rows_in, rows_outside_window=rows_out,
                hours_without_row=WINDOW_HOURS - rows_in,
                first_timestamp=first.strftime("%Y-%m-%dT%H:%M") if first else None,
                last_timestamp=last.strftime("%Y-%m-%dT%H:%M") if last else None)
    return cols, missing, negative, meta


def build(data_root):
    data_root = Path(data_root)
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    plan_lines = (dl / "plan.tsv").read_text().splitlines()
    head = plan_lines[0].split("\t")
    plan = [dict(zip(head, l.split("\t"))) for l in plan_lines[1:] if l.strip()]

    index_rows, stats = [], []
    for entry in sorted(plan, key=lambda r: r["station_abbr"]):
        stn, name = entry["station_abbr"], entry["file_name"]
        path = dl / "hourly" / name
        src_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if src_sha != entry["sha256"]:
            raise SystemExit(f"{name}: sha256 {src_sha} != plan {entry['sha256']}")
        cols, missing, negative, meta = parse_file(path, stn)
        for p in sorted(PARAMS):
            vals = cols[p]
            if len(vals) < 1000:
                raise SystemExit(f"{stn} {p}: only {len(vals)} values")
            if len(set(vals)) < 2:
                raise SystemExit(f"{stn} {p}: constant sample")
            arr = array.array("H", vals)
            if sys.byteorder != "little":
                arr.byteswap()
            blob = arr.tobytes()
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stn}_{p}.bin"
            (data_root / rel).write_bytes(blob)
            zeros = sum(1 for v in vals if v == 0)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(blob),
                "value_count": len(vals),
                "sha256": hashlib.sha256(blob).hexdigest(),
                "station_abbr": stn,
                "parameter_shortname": p,
                "taxon": PARAMS[p][0],
                "taxon_common_en": PARAMS[p][1],
                "unit": "No/m3",
                "min": min(vals),
                "max": max(vals),
                "distinct_values": len(set(vals)),
                "zero_fraction": round(zeros / len(vals), 6),
                "nonzero_count": len(vals) - zeros,
                "missing_dropped": missing[p],
                "negative_dropped": negative[p],
                "rows_in_window": meta["rows_in_window"],
                "hours_without_row": meta["hours_without_row"],
                "rows_outside_window": meta["rows_outside_window"],
                "first_timestamp_utc": meta["first_timestamp"],
                "last_timestamp_utc": meta["last_timestamp"],
                "source_file": name,
                "source_sha256": src_sha,
            }
            index_rows.append(row)
        stats.append({"station_abbr": stn, "file_name": name, **meta,
                      "missing_dropped": missing, "negative_dropped": negative})
        print(f"{stn}: rows_in_window={meta['rows_in_window']} hours_without_row={meta['hours_without_row']} "
              f"missing={sum(missing.values())} negative={sum(negative.values())}")

    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    zero_all = sum(r["zero_fraction"] * r["value_count"] for r in index_rows) / total_values
    summary = {"samples": len(index_rows), "values": total_values, "bytes": total_bytes,
               "overall_zero_fraction": round(zero_all, 4),
               "missing_dropped_total": sum(r["missing_dropped"] for r in index_rows),
               "negative_dropped_total": sum(r["negative_dropped"] for r in index_rows),
               "files": stats}
    (flt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    with open(flt_dir / "zero_fraction_table.tsv", "w") as fh:
        fh.write("station\t" + "\t".join(sorted(PARAMS)) + "\n")
        by = {(r["station_abbr"], r["parameter_shortname"]): r for r in index_rows}
        for stn in sorted({r["station_abbr"] for r in index_rows}):
            fh.write(stn + "\t" + "\t".join(f"{by[(stn, p)]['zero_fraction']:.3f}" for p in sorted(PARAMS)) + "\n")
    print(f"samples={len(index_rows)} values={total_values} bytes={total_bytes} "
          f"overall_zero_fraction={zero_all:.4f}")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "build":
        raise SystemExit("usage: pollen.py build DATA_ROOT")
    build(sys.argv[2])
