#!/usr/bin/env python3
"""Build DWD CDC sub-daily wind force on the Beaufort scale (FK_TER, Bft 0..12), uint8.

Usage: fk.py build <data_root>

Local files only: downloads/<id>/plan.tsv and downloads/<id>/historical/*.zip.

Per station zip:
  * product member produkt_fk_termin_*.txt (latin-1, ';'-separated, header
    STATIONS_ID;MESS_DATUM;QN_4;DK_TER;FK_TER;eor, fields padded with spaces);
  * parameter metadata member Metadaten_Parameter_fk_termin_<id>.txt, one line
    per documented period and parameter: Stations_ID;Von_Datum;Bis_Datum;
    Stationsname;Parameter;Parameterbeschreibung;Einheit;Datenquelle;...;eor.
    Only the FK_TER lines (Einheit 'Bft') are used.

Row checks over EVERY product row (fatal otherwise): exactly 6 fields ending
in 'eor', the station id of the zip, a 10-digit MESS_DATUM (YYYYMMDDHH) that
is strictly increasing (duplicates stop the build), and FK_TER in 0..12 or
-999. Nothing is clamped. DK_TER (direction) is parsed only for the field
count and is never emitted.

Selection, one rule for every station (homogeneity: one Beaufort scale, one
observing lattice of three climate terms per day):
  * Era: MESS_DATUM >= 1936010100. Author-phase probes (56 stations) found
    whole station-years with only even Bft numbers (0/2/4/6/8, an older
    coarser scale mapped onto Beaufort) at several stations before 1905
    (e.g. 00003 Aachen 1891-1894, 01425 1893-1902, 02290 Hohenpeissenberg
    in its 1860s-1870s Saekularstation period) and an even-heavy pre-1900
    distribution; no such year was seen after 1902, and 1936 is a
    conservative margin (it is also the first day of 44 station files; only
    104 of 1147 files begin before 1936). One start year is pinned for all
    stations; the build counts any remaining even-only station-year
    (ingest_stats.json, even_only_station_years) for review.
  * Documented process: the row's date must fall in exactly one FK_TER period
    of the parameter metadata whose Datenquelle is either
      'bak'   - "Klimadaten aus Klimaroutine des DWD (3 Termine: um 07, 14, 21
                MOZ, ab 01.01.1987 07:30,14:30,21:30 MEZ) ... nach
                Beobachteranleitung fuer Klimastationen (BAK)", or
      'synop' - "Klimadaten aus der Klimaroutine nach 1.4.2001, generiert aus
                SYNOP-Meldungen (3 Termine 06, 12, 18 UTC ...)".
    Rows in eMD periods (former East German service; 1967-1990 on the 4
    synoptic terms 00/06/12/18 UTC), KLIDADIGI re-keyed periods (other term
    hours, e.g. 08/14/20 MOZ), Saekularstation periods, other documented
    processes, uncovered dates or ambiguous overlaps are dropped and counted.
  * Term lattice: 'bak' rows must be at hour 07, 14 or 21; 'synop' rows at
    hour 06, 12 or 18. Off-lattice rows are dropped and counted.
  * Missing: FK_TER = -999 rows are dropped (counted); every kept value is a
    Beaufort number 0..12 written unchanged as one uint8, in file (time)
    order. QN_4 (quality level) is not filtered; its distribution over kept
    rows is reported per class.
  * A station is kept when it has >= 1000 kept values and >= 3 distinct
    values. Stations are never merged; one station zip = one sample.
Output: samples/<id>/wind_force_fk_ter_bft_u8/station_<id>.bin
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

DATASET_ID = "dwd_cdc_subdaily_wind_force_beaufort_u8"
SERIES_ID = "wind_force_fk_ter_bft_u8"
HEADER = ["STATIONS_ID", "MESS_DATUM", "QN_4", "DK_TER", "FK_TER", "eor"]
ERA_START = "1936010100"
TERMS = {"bak": ("07", "14", "21"), "synop": ("06", "12", "18")}
MIN_VALID = 1000
MIN_DISTINCT = 3
EVEN_ONLY_MIN_VALUES = 300
MIN_STATIONS = int(os.environ.get("FK_MIN_STATIONS", "100"))  # lowered only for self-tests on a few zips


def classify(src: str) -> str:
    if "eMD" in src:
        return "emd"
    if "generiert aus SYNOP" in src and "06, 12, 18 UTC" in src:
        return "synop"
    if "Klimaroutine des DWD" in src and "(BAK)" in src:
        return "bak"
    if "KLIDADIGI" in src:
        return "klidadigi"
    if "kularstation" in src:
        return "saekular"
    return "other"


def read_zip(path: Path, sid: int) -> tuple[list[str], list[tuple[str, str, str, str]]]:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        prod = [n for n in names if n.startswith("produkt_fk_termin_") and n.endswith(".txt")]
        meta = [n for n in names if n == f"Metadaten_Parameter_fk_termin_{sid:05d}.txt"]
        if len(prod) != 1 or len(meta) != 1:
            raise SystemExit(f"{path.name}: product/parameter members {prod} {meta}")
        lines = z.read(prod[0]).decode("latin-1").splitlines()
        mlines = z.read(meta[0]).decode("latin-1").splitlines()
    segs = []
    if not mlines or not mlines[0].startswith("Stations_ID;Von_Datum;Bis_Datum;"):
        raise SystemExit(f"{path.name}: parameter metadata header {mlines[:1]!r}")
    for ml in mlines[1:]:
        f = [x.strip() for x in ml.split(";")]
        if len(f) < 8 or not f[0].isdigit():
            continue  # legend / generated-by footer lines
        if int(f[0]) != sid:
            raise SystemExit(f"{path.name}: metadata station {f[0]!r}")
        if f[4] != "FK_TER":
            continue
        if f[6] != "Bft":
            raise SystemExit(f"{path.name}: FK_TER unit {f[6]!r} (expected Bft)")
        if len(f[1]) != 8 or len(f[2]) != 8 or not (f[1] + f[2]).isdigit():
            raise SystemExit(f"{path.name}: metadata period {ml!r}")
        segs.append((f[1], f[2], classify(f[7]), f[7]))
    if not segs:
        raise SystemExit(f"{path.name}: no FK_TER periods in parameter metadata")
    return lines, segs


def process_zip(path: Path, sid: int) -> dict:
    lines, segs = read_zip(path, sid)
    if not lines or [c.strip() for c in lines[0].split(";")] != HEADER:
        raise SystemExit(f"{path.name}: product header {lines[:1]!r}")
    st = collections.Counter()
    qn = collections.Counter()
    years: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    vals = bytearray()
    first_ts = last_ts = None
    prev = ""
    for line in lines[1:]:
        if not line.strip():
            continue
        f = line.split(";")
        if len(f) != 6 or f[5].strip() != "eor":
            raise SystemExit(f"{path.name}: product row {line!r}")
        if int(f[0]) != sid:
            raise SystemExit(f"{path.name}: station id {f[0]!r} != {sid}")
        ts = f[1].strip()
        if len(ts) != 10 or not ts.isdigit():
            raise SystemExit(f"{path.name}: MESS_DATUM {ts!r}")
        if ts <= prev:
            raise SystemExit(f"{path.name}: MESS_DATUM not strictly increasing at {ts} after {prev}")
        prev = ts
        v = int(f[4])
        if not (v == -999 or 0 <= v <= 12):
            raise SystemExit(f"{path.name}: FK_TER {v} outside 0..12/-999 at {ts}")
        st["rows_total"] += 1
        if ts < ERA_START:
            st["rows_before_1936_dropped"] += 1
            continue
        day = ts[:8]
        cats = {c for b, e, c, _ in segs if b <= day <= e}
        if not cats:
            st["rows_no_period_dropped"] += 1
            continue
        if len(cats) > 1:
            st["rows_ambiguous_period_dropped"] += 1
            continue
        cat = cats.pop()
        if cat not in TERMS:
            st[f"rows_{cat}_period_dropped"] += 1
            continue
        if ts[8:] not in TERMS[cat]:
            st[f"rows_off_term_{cat}_dropped"] += 1
            continue
        if v == -999:
            st[f"rows_missing_{cat}_dropped"] += 1
            continue
        st[f"rows_kept_{cat}"] += 1
        qn[f"{cat}:QN{f[2].strip()}"] += 1
        years[ts[:4]][v] += 1
        vals.append(v)
        if first_ts is None:
            first_ts = ts
        last_ts = ts
    even_only = sorted(
        y for y, c in years.items()
        if sum(c.values()) >= EVEN_ONLY_MIN_VALUES and not any(k % 2 for k in c) and max(c) >= 2
    )
    info = {
        "stats": dict(st),
        "qn": dict(qn),
        "values": bytes(vals),
        "first": first_ts,
        "last": last_ts,
        "even_only_years": even_only,
        "source_texts": {(c, s) for _, _, c, s in segs},
    }
    n = len(vals)
    if n < MIN_VALID:
        info["excluded"] = f"thin: {n} values (< {MIN_VALID})"
    elif len(set(vals)) < MIN_DISTINCT:
        info["excluded"] = f"degenerate: {len(set(vals))} distinct values"
    return info


def build(root: Path) -> int:
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
    hist_all = collections.Counter()
    qn_all = collections.Counter()
    index_rows = []
    excluded = {}
    totals = collections.Counter()
    source_texts: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    even_only = {}
    for row in plan:
        name, sid_s, st_name, land = row[0], row[3], row[4], row[5]
        info = process_zip(dl / "historical" / name, int(sid_s))
        for k, v in info["stats"].items():
            totals[k] += v
        for c, s in info["source_texts"]:
            source_texts[c][s] += 1
        if "excluded" in info:
            excluded[sid_s] = info["excluded"]
            totals["values_in_excluded_stations"] += len(info["values"])
            continue
        if info["even_only_years"]:
            even_only[sid_s] = info["even_only_years"]
        qn_all.update(info["qn"])
        data = info["values"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid_s}.bin"
        (root / rel).write_bytes(data)
        c = collections.Counter(data)
        hist_all.update(c)
        n = len(data)
        s = info["stats"]
        top = max(c, key=lambda b: c[b])
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": n,
            "value_count": n,
            "sha256": hashlib.sha256(data).hexdigest(),
            "station_id": sid_s,
            "station_name": st_name,
            "bundesland": land,
            "source_zip": name,
            "first_mess_datum": info["first"],
            "last_mess_datum": info["last"],
            "min": min(data),
            "max": max(data),
            "distinct_values": len(c),
            "top_value": top,
            "top_value_share": round(c[top] / n, 6),
            "rows_total": s.get("rows_total", 0),
            "rows_kept_bak": s.get("rows_kept_bak", 0),
            "rows_kept_synop": s.get("rows_kept_synop", 0),
            "rows_missing_dropped": s.get("rows_missing_bak_dropped", 0) + s.get("rows_missing_synop_dropped", 0),
            "rows_before_1936_dropped": s.get("rows_before_1936_dropped", 0),
            "rows_other_dropped": sum(v for k, v in s.items() if k.endswith("_dropped")
                                      and k != "rows_before_1936_dropped" and not k.startswith("rows_missing_")),
        })
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    n_vals = sum(r["value_count"] for r in index_rows)
    sizes = sorted(r["value_count"] for r in index_rows)
    stats = {
        "stations_planned": len(plan),
        "stations_kept": len(index_rows),
        "stations_excluded": excluded,
        "row_totals": dict(sorted(totals.items())),
        "qn4_kept_rows_by_class": dict(sorted(qn_all.items())),
        "datenquelle_texts_by_class": {c: dict(v) for c, v in sorted(source_texts.items())},
        "even_only_station_years": even_only,
        "values_kept": n_vals,
        "bytes_kept": n_vals,
        "values_per_sample_min_median_max": [sizes[0], sizes[len(sizes) // 2], sizes[-1]] if sizes else None,
        "value_histogram": {str(k): hist_all[k] for k in sorted(hist_all)},
        "top_value_share_overall": round(max(hist_all.values()) / n_vals, 6) if n_vals else None,
        "max_station_top_value_share": max((r["top_value_share"] for r in index_rows), default=None),
        "stations_with_bak_rows": sum(1 for r in index_rows if r["rows_kept_bak"]),
        "stations_with_synop_rows": sum(1 for r in index_rows if r["rows_kept_synop"]),
    }
    (filt / "ingest_stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"stations_kept={len(index_rows)} excluded={len(excluded)} values={n_vals} "
          f"sizes(min/median/max)={stats['values_per_sample_min_median_max']}")
    print(f"row_totals={stats['row_totals']}")
    print(f"qn4_kept_rows_by_class={stats['qn4_kept_rows_by_class']}")
    print(f"value_histogram={stats['value_histogram']}")
    print(f"even_only_station_years={sum(len(v) for v in even_only.values())} in {len(even_only)} stations; "
          f"max_station_top_value_share={stats['max_station_top_value_share']}")
    print(f"datenquelle classes={ {c: sum(v.values()) for c, v in source_texts.items()} }")
    if len(index_rows) < MIN_STATIONS:
        raise SystemExit(f"only {len(index_rows)} stations kept; expected several hundred")
    return 0


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != "build":
        print(__doc__, file=sys.stderr)
        return 2
    return build(Path(sys.argv[2]))


if __name__ == "__main__":
    raise SystemExit(main())
