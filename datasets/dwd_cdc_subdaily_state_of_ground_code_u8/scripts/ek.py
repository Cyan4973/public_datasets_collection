#!/usr/bin/env python3
"""Build DWD CDC sub-daily state-of-ground codes (EK_TER, CODE_KL table EK 0..9), uint8.

Usage: ek.py build <data_root>

Local files only: downloads/<id>/plan.tsv and downloads/<id>/historical/*.zip.

Per station zip:
  * product member produkt_ek_termin_*.txt (latin-1, ';'-separated, header
    STATIONS_ID;MESS_DATUM;QN_4;EK_TER;eor, fields padded with spaces);
  * parameter metadata member Metadaten_Parameter_ek_termin_<id>.txt, one line
    per documented period: Stations_ID;Von_Datum;Bis_Datum;Stationsname;
    Parameter;Parameterbeschreibung;Einheit;Datenquelle;Zusatz-Info;...;eor.

Row checks over EVERY product row (fatal otherwise): exactly 5 fields ending
in 'eor', the station id of the zip, a 10-digit MESS_DATUM (YYYYMMDDHH) that
is strictly increasing (duplicates stop the build), and EK_TER in 0..9 or
-999. Nothing is clamped.

Selection, one rule for every station (homogeneity: one code table, one
observing lattice of three climate terms per day):
  * Code-table era: MESS_DATUM >= 1986010100. DWD's CODE_KL (EK -
    Erdbodenzustand in Klimameldungen) documents a different EK coding up to
    31.12.1985 (3 = frozen hard dry, 6 = melting snow cover, 7/8/9 = snow
    depth classes, ...); the data confirm the switch (code 3 drops from ~3-5%
    to ~0 exactly at 1986 at western stations). Earlier rows are dropped.
  * Documented process: the row's date must fall in exactly one EK_TER period
    of the parameter metadata whose Datenquelle is either
      'bak'   - "Klimadaten aus Klimaroutine des DWD (3 Termine: um 07, 14, 21
                MOZ, ab 01.01.1987 07:30,14:30,21:30 MEZ) ... nach
                Beobachteranleitung fuer Klimastationen (BAK)", or
      'synop' - "Klimadaten aus der Klimaroutine nach 1.4.2001, generiert aus
                SYNOP-Meldungen (3 Termine 06, 12, 18 UTC ...)".
    Rows in eMD periods (former East German service, 4 terms 00/06/12/18 UTC
    from 1981 to 1990), other documented processes, uncovered dates or
    ambiguous overlaps are dropped and counted per category.
  * Term lattice: 'bak' rows must be at hour 07, 14 or 21; 'synop' rows at
    hour 06, 12 or 18. Off-lattice rows are dropped and counted.
  * Kept rows stay in file (time) order. EK_TER 0..9 is written unchanged as
    one uint8; -999 (missing) is written in place as 255 and counted
    (index field missing_255_count). Missing rows are not inserted.
  * A station is kept when it has >= 1000 valid (non-255) values, >= 3
    distinct valid codes and a 255 share <= 0.5. Stations are never merged.
Output: samples/<id>/state_of_ground_ek_code_u8/station_<id>.bin
"""
from __future__ import annotations

import collections
import hashlib
import json
import sys
import zipfile
from pathlib import Path

DATASET_ID = "dwd_cdc_subdaily_state_of_ground_code_u8"
SERIES_ID = "state_of_ground_ek_code_u8"
HEADER = ["STATIONS_ID", "MESS_DATUM", "QN_4", "EK_TER", "eor"]
ERA_START = "1986010100"
TERMS = {"bak": ("07", "14", "21"), "synop": ("06", "12", "18")}
MISSING_OUT = 255
MIN_VALID = 1000
MIN_DISTINCT = 3
MAX_MISSING_SHARE = 0.5


def classify(src: str) -> str:
    if "eMD" in src:
        return "emd"
    if "generiert aus SYNOP" in src and "06, 12, 18 UTC" in src:
        return "synop"
    if "Klimaroutine des DWD" in src and "(BAK)" in src:
        return "bak"
    return "other"


def read_zip(path: Path, sid: int) -> tuple[list[str], list[tuple[str, str, str, str]]]:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        prod = [n for n in names if n.startswith("produkt_ek_termin_") and n.endswith(".txt")]
        meta = [n for n in names if n == f"Metadaten_Parameter_ek_termin_{sid:05d}.txt"]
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
        if f[4] != "EK_TER":
            continue
        if len(f[1]) != 8 or len(f[2]) != 8 or not (f[1] + f[2]).isdigit():
            raise SystemExit(f"{path.name}: metadata period {ml!r}")
        segs.append((f[1], f[2], classify(f[7]), f[7]))
    if not segs:
        raise SystemExit(f"{path.name}: no EK_TER periods in parameter metadata")
    return lines, segs


def process_zip(path: Path, sid: int) -> dict:
    lines, segs = read_zip(path, sid)
    if not lines or [c.strip() for c in lines[0].split(";")] != HEADER:
        raise SystemExit(f"{path.name}: product header {lines[:1]!r}")
    st = collections.Counter()
    vals = bytearray()
    first_ts = last_ts = None
    prev = ""
    for line in lines[1:]:
        if not line.strip():
            continue
        f = line.split(";")
        if len(f) != 5 or f[4].strip() != "eor":
            raise SystemExit(f"{path.name}: product row {line!r}")
        if int(f[0]) != sid:
            raise SystemExit(f"{path.name}: station id {f[0]!r} != {sid}")
        ts = f[1].strip()
        if len(ts) != 10 or not ts.isdigit():
            raise SystemExit(f"{path.name}: MESS_DATUM {ts!r}")
        if ts <= prev:
            raise SystemExit(f"{path.name}: MESS_DATUM not strictly increasing at {ts} after {prev}")
        prev = ts
        v = int(f[3])
        if not (v == -999 or 0 <= v <= 9):
            raise SystemExit(f"{path.name}: EK_TER {v} outside 0..9/-999 at {ts}")
        st["rows_total"] += 1
        if ts < ERA_START:
            st["rows_before_1986_dropped"] += 1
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
        st[f"rows_kept_{cat}"] += 1
        if v == -999:
            st["missing_255"] += 1
            vals.append(MISSING_OUT)
        else:
            vals.append(v)
        if first_ts is None:
            first_ts = ts
        last_ts = ts
    info = {
        "stats": dict(st),
        "values": bytes(vals),
        "first": first_ts,
        "last": last_ts,
        "periods": [{"from": b, "to": e, "class": c} for b, e, c, _ in segs],
        "other_sources": sorted({s for _, _, c, s in segs if c == "other"}),
    }
    n = len(vals)
    miss = st["missing_255"]
    valid = n - miss
    if valid < MIN_VALID:
        info["excluded"] = f"thin: {valid} valid values (< {MIN_VALID})"
        return info
    distinct = len(set(vals) - {MISSING_OUT})
    if distinct < MIN_DISTINCT:
        info["excluded"] = f"degenerate: {distinct} distinct codes"
    elif miss > MAX_MISSING_SHARE * n:
        info["excluded"] = f"missing share {miss / n:.3f} > {MAX_MISSING_SHARE}"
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
    index_rows = []
    excluded = {}
    totals = collections.Counter()
    other_sources = collections.Counter()
    for row in plan:
        name, sid_s, st_name, land = row[0], row[3], row[4], row[5]
        info = process_zip(dl / "historical" / name, int(sid_s))
        for k, v in info["stats"].items():
            totals[k] += v
        for s in info["other_sources"]:
            other_sources[s] += 1
        if "excluded" in info:
            excluded[sid_s] = info["excluded"]
            totals["values_in_excluded_stations"] += len(info["values"])
            continue
        data = info["values"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid_s}.bin"
        (root / rel).write_bytes(data)
        c = collections.Counter(data)
        hist_all.update(c)
        n = len(data)
        s = info["stats"]
        valid = [b for b in c if b != MISSING_OUT]
        nvalid = n - c[MISSING_OUT]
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
            "valid_min": min(valid),
            "valid_max": max(valid),
            "missing_255_count": c[MISSING_OUT],
            "distinct_valid_codes": len(valid),
            "top_valid_code": max(valid, key=lambda b: c[b]),
            "top_valid_share": round(max(c[b] for b in valid) / nvalid, 6),
            "rows_total": s.get("rows_total", 0),
            "rows_kept_bak": s.get("rows_kept_bak", 0),
            "rows_kept_synop": s.get("rows_kept_synop", 0),
            "rows_before_1986_dropped": s.get("rows_before_1986_dropped", 0),
            "rows_other_dropped": sum(v for k, v in s.items() if k.endswith("_dropped") and k != "rows_before_1986_dropped"),
        })
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    n_vals = sum(r["value_count"] for r in index_rows)
    sizes = sorted(r["value_count"] for r in index_rows)
    n_valid = n_vals - hist_all[MISSING_OUT]
    stats = {
        "stations_planned": len(plan),
        "stations_kept": len(index_rows),
        "stations_excluded": excluded,
        "row_totals": dict(sorted(totals.items())),
        "other_datenquelle_texts": dict(other_sources),
        "values_kept": n_vals,
        "bytes_kept": n_vals,
        "missing_255_total": hist_all[MISSING_OUT],
        "values_per_sample_min_median_max": [sizes[0], sizes[len(sizes) // 2], sizes[-1]] if sizes else None,
        "value_histogram": {str(k): hist_all[k] for k in sorted(hist_all)},
        "top_valid_share_overall": round(max(v for k, v in hist_all.items() if k != MISSING_OUT) / n_valid, 6) if n_valid else None,
        "max_station_top_valid_share": max((r["top_valid_share"] for r in index_rows), default=None),
        "stations_with_bak_rows": sum(1 for r in index_rows if r["rows_kept_bak"]),
        "stations_with_synop_rows": sum(1 for r in index_rows if r["rows_kept_synop"]),
    }
    (filt / "ingest_stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"stations_kept={len(index_rows)} excluded={len(excluded)} values={n_vals} "
          f"missing_255={hist_all[MISSING_OUT]} sizes(min/median/max)={stats['values_per_sample_min_median_max']}")
    print(f"row_totals={stats['row_totals']}")
    print(f"value_histogram={stats['value_histogram']}")
    print(f"other_datenquelle_texts={len(other_sources)} max_station_top_valid_share={stats['max_station_top_valid_share']}")
    if len(index_rows) < 100:
        raise SystemExit(f"only {len(index_rows)} stations kept; expected several hundred")
    return 0


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != "build":
        print(__doc__, file=sys.stderr)
        return 2
    return build(Path(sys.argv[2]))


if __name__ == "__main__":
    raise SystemExit(main())
