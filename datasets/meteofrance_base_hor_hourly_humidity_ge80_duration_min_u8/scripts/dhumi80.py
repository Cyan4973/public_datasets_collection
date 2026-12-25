#!/usr/bin/env python3
"""Build one uint8 DHUMI80 sample per Météo-France station from the pinned
BASE/HOR decade files H_<dep>_2010-2019.csv.gz (local files only).

Rules (verify_dhumi80.py re-implements them independently):
- Files are streamed with gzip line by line (latin-1, ';'-separated, header
  row); nothing decompressed is written to disk. Columns NUM_POSTE,
  AAAAMMJJHH, DHUMI80 and QDHUMI80 are located by header name. A row whose
  field count differs from the header is fatal.
- NUM_POSTE must be 8 digits starting with the file's département code.
  Rows of a station are taken in stored order; if a station re-appears in a
  later block of the same file its rows are appended in stored order (never
  re-sorted) and the block count is reported. AAAAMMJJHH must be a 10-digit
  timestamp in 2010010100..2019123123, strictly increasing within a station
  (fatal otherwise).
- Blank DHUMI80 cells (hour not measured, or no hygrometer) are dropped.
- QDHUMI80 = 2 ('donnée douteuse en cours de vérification') rows are dropped
  and counted; 0 (protected), 1 (validated) and 9 (filtered) are kept; any
  other quality code next to a non-blank value is fatal.
- A kept DHUMI80 must be a plain decimal integer 0..60 (fatal otherwise) and
  is written unchanged as one uint8.
- Station selection: at least 8,760 kept values (one year of hours), at least
  20 distinct values, and no single value above 90 % of the station's kept
  values (near-constant/stuck hygrometers). Excluded stations are listed with
  the reason in filtered/<id>/build_stats.json.
Output: samples/<id>/dhumi80_minutes_u8/station_<NUM_POSTE>.bin plus
index/<id>/samples.jsonl (sorted by NUM_POSTE).
"""
from __future__ import annotations

import collections
import gzip
import hashlib
import json
import os
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor

DATASET_ID = "meteofrance_base_hor_hourly_humidity_ge80_duration_min_u8"
SERIES_ID = "dhumi80_minutes_u8"
TS_MIN, TS_MAX = 2010010100, 2019123123
MIN_VALUES = 8760
MIN_DISTINCT = 20
MAX_MODE_SHARE = 0.90
KEEP_Q = {"0", "1", "9"}
DOUBTFUL_Q = "2"
VALID_INT = {str(i): i for i in range(61)}


class SourceError(Exception):
    pass


def parse_file(path: str, dep: str) -> dict:
    """Return {station: {...}} in first-appearance order for one decade file."""
    stations: dict[str, dict] = {}
    order: list[str] = []
    current = None
    with gzip.open(path, "rt", encoding="latin-1", newline="") as g:
        header = g.readline().rstrip("\r\n").split(";")
        ncol = len(header)
        try:
            i_st = header.index("NUM_POSTE")
            i_nom = header.index("NOM_USUEL")
            i_ts = header.index("AAAAMMJJHH")
            i_v = header.index("DHUMI80")
            i_q = header.index("QDHUMI80")
        except ValueError as exc:
            raise SourceError(f"{path}: missing column {exc}") from exc
        lineno = 1
        for line in g:
            lineno += 1
            c = line.rstrip("\r\n").split(";")
            if len(c) != ncol:
                if len(c) == 1 and c[0] == "":
                    continue
                raise SourceError(f"{path}:{lineno}: {len(c)} fields, header has {ncol}")
            st = c[i_st]
            if st != current:
                rec = stations.get(st)
                if rec is None:
                    if len(st) != 8 or not st.isdigit() or not st.startswith(dep):
                        raise SourceError(f"{path}:{lineno}: NUM_POSTE {st!r} not an 8-digit id of département {dep}")
                    rec = {"name": c[i_nom], "rows": 0, "blank": 0, "doubtful": 0, "blocks": 0,
                           "last_ts": 0, "first_ts": 0, "values": bytearray(), "q": collections.Counter()}
                    stations[st] = rec
                    order.append(st)
                rec["blocks"] += 1
                current = st
            ts_s = c[i_ts]
            if len(ts_s) != 10 or not ts_s.isdigit():
                raise SourceError(f"{path}:{lineno}: bad AAAAMMJJHH {ts_s!r}")
            ts = int(ts_s)
            if ts < TS_MIN or ts > TS_MAX:
                raise SourceError(f"{path}:{lineno}: AAAAMMJJHH {ts} outside 2010-2019")
            if ts <= rec["last_ts"]:
                raise SourceError(f"{path}:{lineno}: station {st} timestamp {ts} not after {rec['last_ts']}")
            if not rec["first_ts"]:
                rec["first_ts"] = ts
            rec["last_ts"] = ts
            rec["rows"] += 1
            v = c[i_v]
            if v == "":
                rec["blank"] += 1
                continue
            q = c[i_q]
            if q == DOUBTFUL_Q:
                rec["doubtful"] += 1
                continue
            if q not in KEEP_Q:
                raise SourceError(f"{path}:{lineno}: station {st} unexpected QDHUMI80 {q!r} for value {v!r}")
            iv = VALID_INT.get(v)
            if iv is None:
                raise SourceError(f"{path}:{lineno}: station {st} DHUMI80 {v!r} not an integer 0..60")
            rec["values"].append(iv)
            rec["q"][q] += 1
    return {"dep": dep, "path": path, "order": order, "stations": stations, "lines": lineno}


def _worker(args):
    path, dep = args
    res = parse_file(path, dep)
    for rec in res["stations"].values():
        rec["values"] = bytes(rec["values"])
        rec["q"] = dict(rec["q"])
    return res


def selection_reason(values: bytes) -> str:
    n = len(values)
    if n < MIN_VALUES:
        return f"too_few_values({n}<{MIN_VALUES})"
    hist = collections.Counter(values)
    if len(hist) < MIN_DISTINCT:
        return f"too_few_distinct({len(hist)}<{MIN_DISTINCT})"
    top_v, top_n = hist.most_common(1)[0]
    if top_n / n > MAX_MODE_SHARE:
        return f"near_constant(value {top_v} share {top_n / n:.3f}>{MAX_MODE_SHARE})"
    return ""


def read_sources(recipe_dir: str) -> list[tuple[str, str]]:
    rows = []
    with open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8") as f:
        next(f)
        for line in f:
            if line.strip():
                dep = line.split("\t")[0]
                rows.append((dep, f"H_{dep}_2010-2019.csv.gz"))
    return rows


def build(data_root: str, recipe_dir: str) -> None:
    dl = os.path.join(data_root, "downloads", DATASET_ID, "hor")
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    sources = read_sources(recipe_dir)
    jobs = [(os.path.join(dl, name), dep) for dep, name in sources]
    for p, _ in jobs:
        if not os.path.isfile(p):
            sys.exit(f"missing {p}; run download.sh first")
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(flt_dir, exist_ok=True)

    nproc = max(1, min(8, (os.cpu_count() or 2)))
    with ProcessPoolExecutor(max_workers=nproc) as ex:
        results = list(ex.map(_worker, jobs))

    seen = set()
    station_stats = []
    index_rows = []
    totals = collections.Counter()
    for res in results:
        totals["files"] += 1
        totals["rows"] += res["lines"] - 1
        for st in res["order"]:
            if st in seen:
                sys.exit(f"station {st} appears in more than one file")
            seen.add(st)
            rec = res["stations"][st]
            vals = rec["values"]
            totals["stations_in_files"] += 1
            totals["blank"] += rec["blank"]
            totals["doubtful"] += rec["doubtful"]
            entry = {"station": st, "name": rec["name"], "dep": res["dep"], "rows": rec["rows"],
                     "blank": rec["blank"], "doubtful": rec["doubtful"], "kept": len(vals),
                     "blocks": rec["blocks"], "first_ts": rec["first_ts"], "last_ts": rec["last_ts"],
                     "quality_codes": rec["q"]}
            if not vals:
                entry["status"] = "excluded:no_dhumi80"
                totals["stations_no_dhumi80"] += 1
                station_stats.append(entry)
                continue
            hist = collections.Counter(vals)
            entry.update({"distinct": len(hist), "share0": round(hist[0] / len(vals), 4),
                          "share60": round(hist[60] / len(vals), 4),
                          "top_values": hist.most_common(6)})
            reason = selection_reason(vals)
            if reason:
                entry["status"] = "excluded:" + reason
                totals["stations_excluded"] += 1
                station_stats.append(entry)
                continue
            entry["status"] = "kept"
            station_stats.append(entry)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{st}.bin"
            with open(os.path.join(data_root, rel), "wb") as f:
                f.write(vals)
            totals["stations_kept"] += 1
            totals["values_kept"] += len(vals)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(vals), "value_count": len(vals),
                "station_id": st, "station_name": rec["name"], "departement": res["dep"],
                "first_timestamp": rec["first_ts"], "last_timestamp": rec["last_ts"],
                "source_rows": rec["rows"], "dropped_blank": rec["blank"], "dropped_doubtful": rec["doubtful"],
                "source_blocks": rec["blocks"], "min": min(vals), "max": max(vals),
                "distinct_values": len(hist), "sha256": hashlib.sha256(vals).hexdigest(),
            })
    index_rows.sort(key=lambda r: r["station_id"])
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in index_rows)
    summary = dict(totals)
    summary["total_size_bytes"] = sum(sizes)
    summary["median_values"] = sizes[len(sizes) // 2] if sizes else 0
    summary["multi_block_stations"] = sum(1 for s in station_stats if s["blocks"] > 1)
    with open(os.path.join(flt_dir, "build_stats.json"), "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "stations": station_stats}, f, ensure_ascii=False, indent=1)
    print(json.dumps(summary, sort_keys=True))
    kept = [s for s in station_stats if s["status"] == "kept"]
    dist = collections.Counter(min(s["distinct"], 61) for s in kept)
    print("kept stations by distinct-value count:", dict(sorted(dist.items())))
    for s in station_stats:
        if s["status"].startswith("excluded:") and s["status"] != "excluded:no_dhumi80" and s["kept"] >= 1000:
            print("excluded", s["station"], s["name"], s["status"])
    if not index_rows:
        sys.exit("no samples produced")


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "build":
        sys.exit("usage: dhumi80.py build <data_root> <recipe_dir>")
    try:
        build(sys.argv[2], sys.argv[3])
    except SourceError as exc:
        sys.exit(f"source error: {exc}")
