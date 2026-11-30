#!/usr/bin/env python3
"""Build AEMO NEM 5-minute dispatch RRP samples (one region-month per sample).

Usage:
  aemo_rrp.py build --recipe-dir DIR --data-root DIR

Reads only local zips listed in scripts/resources.tsv. For each month:
  * stream the single MMSDM CSV member with csv.reader;
  * key columns on the most recent 'I,DISPATCH,PRICE,<ver>' header row;
  * keep 'D,DISPATCH,PRICE' rows with INTERVENTION == "0" whose SETTLEMENTDATE
    lies in (month_start, next_month_start] (5-minute interval-ending times);
  * dedupe on (SETTLEMENTDATE, REGIONID): identical RRP text collapses, a
    conflicting duplicate keeps the row with the greatest (LASTCHANGED, RUNNO);
  * sort by SETTLEMENTDATE, parse RRP with float(), pack '<d';
  * report (never fill) missing 5-minute intervals.
"""
from __future__ import annotations

import argparse
import array
import csv
import datetime as dt
import hashlib
import io
import json
import math
import sys
import zipfile
from pathlib import Path

DATASET_ID = "aemo_nem_dispatch_regional_rrp_f64"
SERIES_ID = "aemo_nem_dispatch_rrp_f64"
REGIONS = ("NSW1", "QLD1", "SA1", "TAS1", "VIC1")
STEP = dt.timedelta(minutes=5)
TS_FMT = "%Y/%m/%d %H:%M:%S"


def load_resources(recipe_dir: Path) -> list[dict]:
    rows = []
    for line in (recipe_dir / "scripts" / "resources.tsv").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        month, name, size, sha, url = line.split("\t")
        rows.append({"month": month, "upstream_name": name, "size_bytes": int(size),
                     "sha256": sha, "url": url, "local_name": name.replace("#", "_")})
    return rows


def month_window(month: str) -> tuple[dt.datetime, dt.datetime]:
    y, m = int(month[:4]), int(month[4:])
    start = dt.datetime(y, m, 1)
    end = dt.datetime(y + (m == 12), 1 if m == 12 else m + 1, 1)
    return start, end


def parse_month(zip_path: Path, month: str) -> tuple[dict, dict]:
    start, end = month_window(month)
    stats = {"d_rows": 0, "intervention_rows": 0, "out_of_window_rows": 0,
             "identical_duplicates": 0, "conflicting_duplicates": 0, "header_versions": []}
    kept: dict[tuple[str, str], tuple[str, str, int]] = {}  # (sd, region) -> (rrp_text, lastchanged, runno)
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        if len(infos) != 1:
            raise SystemExit(f"{zip_path}: expected one member")
        header = None
        with archive.open(infos[0]) as raw:
            for row in csv.reader(io.TextIOWrapper(raw, encoding="ascii", newline="")):
                if not row or row[0] not in ("I", "D") or row[1:3] != ["DISPATCH", "PRICE"]:
                    continue
                if row[0] == "I":
                    header = {name: i for i, name in enumerate(row)}
                    stats["header_versions"].append(row[3])
                    continue
                if header is None:
                    raise SystemExit(f"{zip_path}: D row before I header")
                stats["d_rows"] += 1
                interv = row[header["INTERVENTION"]]
                if interv not in ("0", "1"):
                    raise SystemExit(f"{zip_path}: unexpected INTERVENTION {interv!r}")
                if interv != "0":
                    stats["intervention_rows"] += 1
                    continue
                sd = row[header["SETTLEMENTDATE"]]
                ts = dt.datetime.strptime(sd, TS_FMT)
                if not (start < ts <= end):
                    stats["out_of_window_rows"] += 1
                    continue
                if (ts - start) % STEP:
                    raise SystemExit(f"{zip_path}: off-grid SETTLEMENTDATE {sd}")
                region = row[header["REGIONID"]]
                if region not in REGIONS:
                    raise SystemExit(f"{zip_path}: unexpected REGIONID {region!r}")
                rrp = row[header["RRP"]].strip()
                value = float(rrp)  # blank or malformed RRP is fatal
                if not math.isfinite(value):
                    raise SystemExit(f"{zip_path}: non-finite RRP {rrp!r} at {sd} {region}")
                cand = (rrp, row[header["LASTCHANGED"]], int(row[header["RUNNO"]]))
                key = (sd, region)
                prev = kept.get(key)
                if prev is None:
                    kept[key] = cand
                elif float(prev[0]) == value:
                    stats["identical_duplicates"] += 1
                    if cand[1:] > prev[1:]:
                        kept[key] = cand
                else:
                    stats["conflicting_duplicates"] += 1
                    if cand[1:] > prev[1:]:
                        kept[key] = cand
    stats["header_versions"] = sorted(set(stats["header_versions"]))
    per_region: dict[str, list[tuple[str, float]]] = {r: [] for r in REGIONS}
    for (sd, region), (rrp, _lc, _rn) in kept.items():
        per_region[region].append((sd, float(rrp)))
    for region in REGIONS:
        per_region[region].sort()
    return per_region, stats


def expected_stamps(month: str) -> list[str]:
    start, end = month_window(month)
    out, ts = [], start + STEP
    while ts <= end:
        out.append(ts.strftime(TS_FMT))
        ts += STEP
    return out


def build(recipe_dir: Path, data_root: Path) -> None:
    if sys.byteorder != "little":
        raise SystemExit("this builder assumes a little-endian host for array('d').tobytes()")
    downloads = data_root / "downloads" / DATASET_ID
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (samples_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()
    index_rows, month_stats = [], []
    totals = {"values": 0, "bytes": 0, "missing_intervals": 0}
    for res in load_resources(recipe_dir):
        month = res["month"]
        zip_path = downloads / res["local_name"]
        if not zip_path.is_file() or zip_path.stat().st_size != res["size_bytes"]:
            raise SystemExit(f"missing or wrong-sized local download {zip_path}; run download.sh")
        per_region, stats = parse_month(zip_path, month)
        expected = expected_stamps(month)
        stats.update({"month": month, "source": res["upstream_name"], "regions": {}})
        for region in REGIONS:
            series = per_region[region]
            stamps = {sd for sd, _ in series}
            missing = [s for s in expected if s not in stamps]
            values = array.array("d", (v for _, v in series))
            if len(values) < 1000:
                raise SystemExit(f"{month} {region}: only {len(values)} values")
            payload = values.tobytes()
            rel = Path("samples") / DATASET_ID / SERIES_ID / f"{month}_{region}.bin"
            (data_root / rel).write_bytes(payload)
            stored = array.array("d", payload)
            row = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel.as_posix(),
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(payload), "value_count": len(values),
                "region_id": region, "month": month,
                "first_settlementdate": series[0][0], "last_settlementdate": series[-1][0],
                "expected_intervals": len(expected), "missing_intervals": len(missing),
                "min": min(stored), "max": max(stored),
                "distinct_values": len(set(stored)),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "source_resource": res["upstream_name"],
            }
            index_rows.append(row)
            stats["regions"][region] = {"values": len(values), "missing_intervals": len(missing),
                                        "missing_first": missing[:20]}
            totals["values"] += len(values)
            totals["bytes"] += len(payload)
            totals["missing_intervals"] += len(missing)
        month_stats.append(stats)
        print(f"month={month} d_rows={stats['d_rows']} interv={stats['intervention_rows']} "
              f"oow={stats['out_of_window_rows']} dup={stats['identical_duplicates']} "
              f"conflict={stats['conflicting_duplicates']} "
              f"missing={sum(r['missing_intervals'] for r in stats['regions'].values())}")
    with index_path.open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index_rows),
               "first_month": month_stats[0]["month"], "last_month": month_stats[-1]["month"],
               **totals, "months": month_stats}
    stats_path.write_text(json.dumps(summary, indent=1) + "\n")
    print(f"samples={len(index_rows)} values={totals['values']} bytes={totals['bytes']} "
          f"missing_intervals={totals['missing_intervals']}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["build"])
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()
    build(args.recipe_dir, args.data_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
