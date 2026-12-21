#!/usr/bin/env python3
"""Build DWD CDC derived_germany soil v2: BFGL01_AG (0-10 cm soil moisture under grass, loamy silt, % nFK), uint8.

Usage: soil.py build <data_root>

Local files only: downloads/<id>/plan.tsv and downloads/<id>/historical/*.txt.gz.

Per station file (gzip, ASCII/latin-1 text, ';'-separated, tokens padded with
spaces, every row ends with the token 'eor' followed by trailing spaces):
  * header: first two tokens 'Stationsindex', 'Datum', last token 'eor';
    BFGL01_AG must occur exactly once and is located by NAME, never by position.
  * every row must have the header's token count and end with 'eor';
    Stationsindex must equal the station id in the file name; Datum must be an
    8-digit valid calendar date YYYYMMDD, strictly increasing (fatal otherwise).
  * BFGL01_AG (stripped) a decimal integer 0..255 -> kept unchanged as one
    uint8, in file (date) order. Observed range in the authoring probes: 1..129.
  * BFGL01_AG empty, '-9999', '-999', '-99', '-99.9' or '-999.0' (DWD CDC missing
    conventions; none observed in 17 probed files, 181,168 rows) -> row
    dropped and counted (rows_missing_dropped).
  * any other token (non-integer, decimal point, negative, > 255) -> fatal.
  * calendar gaps between consecutive dates are counted (date_gaps,
    missing_days_in_gaps), never filled or interpolated.
  * station kept when >= 1000 values remain and >= 2 distinct values occur;
    otherwise excluded and listed in ingest_stats.json.
Output: samples/<id>/bfgl01_ag_nfk_u8/station_<5-digit id>.bin, one per kept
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

DATASET_ID = "dwd_cdc_derived_soil_daily_grass_topsoil_moisture_nfk_u8"
SERIES_ID = "bfgl01_ag_nfk_u8"
FIELD = "BFGL01_AG"
MIN_VALUES = 1000
MIN_DISTINCT = 2
MISSING = {"", "-9999", "-9999.0", "-999", "-99", "-99.9", "-999.0"}


def parse_text(text: str, sid: int, label: str) -> dict:
    lines = text.splitlines()
    if not lines:
        raise SystemExit(f"{label}: empty file")
    header = [h.strip() for h in lines[0].split(";")]
    if header[:2] != ["Stationsindex", "Datum"] or header[-1] != "eor":
        raise SystemExit(f"{label}: header {lines[0][:120]!r}")
    if header.count(FIELD) != 1:
        raise SystemExit(f"{label}: {FIELD} occurs {header.count(FIELD)} times in header")
    col = header.index(FIELD)
    ncol = len(header)
    vals = bytearray()
    st = collections.Counter()
    prev = None
    first = last = None
    for n, line in enumerate(lines[1:], start=2):
        if not line.strip():
            raise SystemExit(f"{label}:{n}: blank line")
        f = line.split(";")
        if len(f) != ncol or f[-1].strip() != "eor":
            raise SystemExit(f"{label}:{n}: {len(f)} tokens (want {ncol}, ending 'eor'): {line[:80]!r}")
        if int(f[0].strip()) != sid:
            raise SystemExit(f"{label}:{n}: station {f[0]!r} != {sid}")
        ds = f[1].strip()
        if len(ds) != 8 or not ds.isdigit():
            raise SystemExit(f"{label}:{n}: bad date {ds!r}")
        d = datetime.date(int(ds[:4]), int(ds[4:6]), int(ds[6:]))
        if prev is not None:
            step = (d - prev).days
            if step <= 0:
                raise SystemExit(f"{label}:{n}: date {ds} not strictly increasing")
            if step > 1:
                st["date_gaps"] += 1
                st["missing_days_in_gaps"] += step - 1
        prev = d
        if first is None:
            first = d
        last = d
        st["rows"] += 1
        tok = f[col].strip()
        if tok in MISSING:
            st["rows_missing_dropped"] += 1
            continue
        if not tok.isdigit() or not tok.isascii():
            raise SystemExit(f"{label}:{n}: {FIELD} token {tok!r} is not a non-negative integer")
        v = int(tok)
        if v > 255:
            raise SystemExit(f"{label}:{n}: {FIELD} {v} outside 0..255")
        vals.append(v)
    if first is None:
        raise SystemExit(f"{label}: no data rows")
    return {"values": bytes(vals), "stats": st, "first": first, "last": last}


def parse_file(path: Path, sid: int) -> dict:
    return parse_text(gzip.decompress(path.read_bytes()).decode("latin-1"), sid, path.name)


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
            "source_field": FIELD,
            "first_date": r["first"].isoformat(),
            "last_date": r["last"].isoformat(),
            "rows": r["stats"]["rows"],
            "rows_missing_dropped": r["stats"]["rows_missing_dropped"],
            "date_gaps": r["stats"]["date_gaps"],
            "missing_days_in_gaps": r["stats"]["missing_days_in_gaps"],
            "distinct_values": len(c),
        })
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    sizes = sorted(r["value_count"] for r in rows_out)
    total = sum(sizes)
    mode_v, mode_n = (hist.most_common(1)[0] if hist else (None, 0))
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
        "global_min": min(hist) if hist else None,
        "global_max": max(hist) if hist else None,
        "distinct_values": len(hist),
        "mode_value": mode_v,
        "mode_share": round(mode_n / total, 6) if total else 0,
        "share_above_100": round(sum(n for k, n in hist.items() if k > 100) / total, 6) if total else 0,
        "min_sample_values": sizes[0] if sizes else 0,
        "median_sample_values": sizes[len(sizes) // 2] if sizes else 0,
        "max_sample_values": sizes[-1] if sizes else 0,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded_stations"}, ensure_ascii=False))
    print(f"excluded_stations={len(excluded)} " + " ".join(f"{e['station_id']}({e['values']},{e['reason']})" for e in excluded))
    if not rows_out:
        raise SystemExit("no samples written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
