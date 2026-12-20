#!/usr/bin/env python3
"""Build DWD CDC woodland fire danger index (WBI) recomputed v2-3--0: daily level 1..5, uint8.

Usage: wbi.py build <data_root>

Local files only: downloads/<id>/plan.tsv and downloads/<id>/historical/*.csv.gz.

Per station file (gzip, ASCII/latin-1 text, LF or CRLF, ';'-separated):
  * header must be exactly 'Stationsindex;Datum;WBI'.
  * every row must have 3 fields; Stationsindex must equal the station id in
    the file name; Datum must be an 8-digit valid calendar date YYYYMMDD and
    strictly increasing (fatal otherwise).
  * WBI (stripped) an integer 1..5 -> kept unchanged as one uint8, in file
    (date) order.
  * WBI empty or '-999' (the DWD CDC missing convention; none observed in the
    probed files) -> row dropped and counted (rows_missing_dropped).
  * any other WBI value (0, 6, -1, non-integer, ...) -> fatal.
  * calendar gaps between consecutive dates are counted (date_gaps,
    missing_days_in_gaps) but never filled or interpolated.
  * station kept when >= 1000 values remain and at least 2 distinct levels
    occur (rejects constant series); otherwise excluded and counted.
Output: samples/<id>/wbi_level_u8/station_<5-digit id>.bin, one per kept
station, plus index/<id>/samples.jsonl and filtered/<id>/ingest_stats.json.
"""
from __future__ import annotations

import collections
import datetime
import gzip
import hashlib
import json
import shutil
import sys
from pathlib import Path

DATASET_ID = "dwd_cdc_woodland_fire_danger_wbi_level_u8"
SERIES_ID = "wbi_level_u8"
HEADER = "Stationsindex;Datum;WBI"
MIN_VALUES = 1000
MIN_DISTINCT = 2
MISSING = {"", "-999"}


def parse_file(path: Path, sid: int) -> dict:
    text = gzip.decompress(path.read_bytes()).decode("latin-1")
    lines = text.splitlines()
    if not lines or lines[0].strip() != HEADER:
        raise SystemExit(f"{path.name}: header {lines[:1]!r}")
    vals = bytearray()
    st = collections.Counter()
    prev = None
    first = last = None
    for n, line in enumerate(lines[1:], start=2):
        if not line.strip():
            raise SystemExit(f"{path.name}:{n}: blank line")
        f = line.split(";")
        if len(f) != 3:
            raise SystemExit(f"{path.name}:{n}: {len(f)} fields: {line!r}")
        if int(f[0].strip()) != sid:
            raise SystemExit(f"{path.name}:{n}: station {f[0]!r} != {sid}")
        ds = f[1].strip()
        if len(ds) != 8 or not ds.isdigit():
            raise SystemExit(f"{path.name}:{n}: bad date {ds!r}")
        d = datetime.date(int(ds[:4]), int(ds[4:6]), int(ds[6:]))
        if prev is not None:
            step = (d - prev).days
            if step <= 0:
                raise SystemExit(f"{path.name}:{n}: date {ds} not strictly increasing")
            if step > 1:
                st["date_gaps"] += 1
                st["missing_days_in_gaps"] += step - 1
        prev = d
        if first is None:
            first = d
        last = d
        st["rows"] += 1
        w = f[2].strip()
        if w in MISSING:
            st["rows_missing_dropped"] += 1
            continue
        if w not in ("1", "2", "3", "4", "5"):
            raise SystemExit(f"{path.name}:{n}: WBI {w!r} outside 1..5")
        vals.append(int(w))
    return {"values": bytes(vals), "stats": st, "first": first, "last": last}


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != "build":
        print(__doc__, file=sys.stderr)
        return 2
    root = Path(sys.argv[2])
    dl = root / "downloads" / DATASET_ID
    plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    rows_out = []
    excluded = []
    totals = collections.Counter()
    hist = collections.Counter()
    for name, size, _mtime, sid_s, sname, land, *_ in plan:
        sid = int(sid_s)
        r = parse_file(dl / "historical" / name, sid)
        v = r["values"]
        totals.update(r["stats"])
        totals["files"] += 1
        c = collections.Counter(v)
        if len(v) < MIN_VALUES or len(c) < MIN_DISTINCT:
            reason = f"<{MIN_VALUES} values" if len(v) < MIN_VALUES else "constant"
            excluded.append({"station_id": sid, "file_name": name, "values": len(v), "reason": reason,
                             "first_date": r["first"].isoformat(), "last_date": r["last"].isoformat()})
            totals["excluded_values"] += len(v)
            continue
        hist.update(c)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid:05d}.bin"
        (root / rel).write_bytes(v)
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(v),
            "value_count": len(v),
            "min": min(v),
            "max": max(v),
            "sha256": hashlib.sha256(v).hexdigest(),
            "station_id": sid,
            "station_name": sname,
            "bundesland": land,
            "source_file": name,
            "first_date": r["first"].isoformat(),
            "last_date": r["last"].isoformat(),
            "rows": r["stats"]["rows"],
            "rows_missing_dropped": r["stats"]["rows_missing_dropped"],
            "date_gaps": r["stats"]["date_gaps"],
            "missing_days_in_gaps": r["stats"]["missing_days_in_gaps"],
            "level_counts": [c.get(k, 0) for k in range(1, 6)],
        })
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    sizes = sorted(r["value_count"] for r in rows_out)
    total = sum(sizes)
    stats = {
        "files": totals["files"],
        "rows": totals["rows"],
        "rows_missing_dropped": totals["rows_missing_dropped"],
        "date_gaps": totals["date_gaps"],
        "missing_days_in_gaps": totals["missing_days_in_gaps"],
        "samples": len(rows_out),
        "values": total,
        "excluded_stations": excluded,
        "excluded_values": totals["excluded_values"],
        "level_histogram_1_to_5": [hist.get(k, 0) for k in range(1, 6)],
        "min_sample_values": sizes[0] if sizes else 0,
        "median_sample_values": sizes[len(sizes) // 2] if sizes else 0,
        "max_sample_values": sizes[-1] if sizes else 0,
        "max_station_level1_share": max((r["level_counts"][0] / r["value_count"] for r in rows_out), default=0),
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded_stations"}, ensure_ascii=False))
    print(f"excluded_stations={len(excluded)} " + " ".join(f"{e['station_id']}({e['values']},{e['reason']})" for e in excluded))
    if not rows_out:
        raise SystemExit("no samples written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
