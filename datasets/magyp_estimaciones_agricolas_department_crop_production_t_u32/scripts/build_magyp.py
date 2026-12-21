#!/usr/bin/env python3
"""Build per-campaign uint32 produccion_tm samples from the MAGyP CSV.

Pure standard library (csv.DictReader). Policy:
  * header must equal policy.HEADER; every row has 11 fields;
  * numeric columns must be ASCII digit strings (blank/decimal/negative fatal);
  * produccion_tm must be <= 2^32-1; zeros are genuine and kept;
  * row drops: see policy.py (aggregate totals whose components are present,
    'trigo candeal' subset of the kept 'trigo total', 8 NULL-location rows);
  * rows are grouped by 'campania'; inside a campaign the published file order
    (crop block, then province/department) is kept. One sample per campaign.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import policy as P  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    src = Path(args.csv)
    if src.stat().st_size != P.CSV_SIZE:
        raise SystemExit(f"{src}: size {src.stat().st_size} != pinned {P.CSV_SIZE}")

    with open(src, encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if header != P.HEADER:
            raise SystemExit(f"unexpected header {header}")
        rows = []
        for i, f in enumerate(reader, 2):
            if len(f) != len(P.HEADER):
                raise SystemExit(f"line {i}: {len(f)} fields")
            r = dict(zip(P.HEADER, f))
            for col in P.NUMERIC_COLUMNS + ["anio"]:
                v = r[col]
                if not (v.isascii() and v.isdigit()):
                    raise SystemExit(f"line {i}: {col}={v!r} is not a non-negative integer")
            if r["cultivo"] not in P.CROPS:
                raise SystemExit(f"line {i}: unknown cultivo {r['cultivo']!r}")
            rows.append(r)
    if len(rows) != P.CSV_ROWS:
        raise SystemExit(f"{len(rows)} data rows, expected {P.CSV_ROWS}")

    present = {(r["campania"], r["provincia_id"], r["departamento_id"], r["cultivo"]) for r in rows}
    per_camp: dict[str, list[int]] = collections.OrderedDict(
        (P.campaign_label(y), []) for y in range(P.FIRST_CAMPAIGN, P.LAST_CAMPAIGN + 1))
    crops_per_camp: dict[str, set] = collections.defaultdict(set)
    dropped = collections.Counter()
    for r in rows:
        c = r["cultivo"]
        camp = r["campania"]
        if camp not in per_camp:
            raise SystemExit(f"unexpected campania {camp!r}")
        if r["provincia_id"] == P.NULL_TOKEN or r["departamento_id"] == P.NULL_TOKEN:
            dropped["null_location"] += 1
            continue
        if c in P.SUBSET_CROPS:
            dropped[c] += 1
            continue
        comps = P.TOTAL_COMPONENTS.get(c)
        if comps and any((camp, r["provincia_id"], r["departamento_id"], x) in present for x in comps):
            dropped[c] += 1
            continue
        v = int(r["produccion_tm"])
        if v > P.U32_MAX:
            raise SystemExit(f"produccion_tm {v} exceeds uint32")
        per_camp[camp].append(v)
        crops_per_camp[camp].add(c)
    if dropped["null_location"] > P.MAX_NULL_LOCATION_ROWS:
        raise SystemExit(f"{dropped['null_location']} NULL-location rows (cap {P.MAX_NULL_LOCATION_ROWS})")

    out_dir = data_root / "samples" / P.DATASET_ID / P.SERIES_ID
    index_dir = data_root / "index" / P.DATASET_ID
    filt_dir = data_root / "filtered" / P.DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    index_rows = []
    for camp, vals in per_camp.items():
        if len(vals) < 1000:
            raise SystemExit(f"{camp}: only {len(vals)} values")
        arr = array("I", vals)
        if arr.itemsize != 4:
            raise SystemExit("array('I') is not 4 bytes")
        if sys.byteorder != "little":
            arr.byteswap()
        blob = arr.tobytes()
        rel = Path("samples") / P.DATASET_ID / P.SERIES_ID / P.sample_name(camp)
        (data_root / rel).write_bytes(blob)
        top = collections.Counter(vals).most_common(1)[0]
        row = {
            "dataset_id": P.DATASET_ID,
            "series_id": P.SERIES_ID,
            "sample_path": rel.as_posix(),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(blob),
            "value_count": len(vals),
            "campania": camp,
            "crop_count": len(crops_per_camp[camp]),
            "min": min(vals),
            "max": max(vals),
            "zero_count": sum(1 for x in vals if x == 0),
            "gt_65535_count": sum(1 for x in vals if x > 0xFFFF),
            "distinct": len(set(vals)),
            "top_value": top[0],
            "top_value_frac": round(top[1] / len(vals), 6),
            "sha256": hashlib.sha256(blob).hexdigest(),
            "source_file": P.CSV_NAME,
            "source_field": "produccion_tm",
        }
        index_rows.append(row)
        print(f"campania={camp} values={row['value_count']} crops={row['crop_count']} max={row['max']} "
              f"zeros={row['zero_count']} gt65535={row['gt_65535_count']} distinct={row['distinct']}")

    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    total_vals = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    stats = {"source_rows": len(rows), "dropped": dict(dropped), "samples": len(index_rows),
             "values": total_vals, "bytes": total_bytes}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1) + "\n",
                                                encoding="utf-8")
    print(f"summary samples={len(index_rows)} values={total_vals} bytes={total_bytes} dropped={dict(dropped)}")


if __name__ == "__main__":
    main()
