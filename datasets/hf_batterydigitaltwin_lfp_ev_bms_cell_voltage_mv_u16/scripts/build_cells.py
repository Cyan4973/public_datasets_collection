#!/usr/bin/env python3
"""Build uint16 per-cell BMS voltage samples (one per complete vehicle-day).

Input: the pinned 40,000,000-byte windows of vehicleNN.csv (one per vehicle,
listed in windows.tsv). Each window starts and ends mid-row, so text before
the first row start and the last (possibly truncated) row are discarded, as
are the first and last calendar day seen in the window (partial days).

A CSV row is one BMS frame. The cell_battery_voltage field is a quoted,
numpy-style multi-line list "[3.315 3.316 ...]" of 102 decimal volts; csv.reader
handles the embedded newlines. Volts are converted to integer millivolts by
exact decimal-string arithmetic (<= 3 fractional digits, else fatal).

Frame validity (else the frame is dropped and counted by reason):
  - 17 fields, cell_battery_total == 102, exactly 102 cell tokens
  - every cell is 0 (missing reading, kept natively) or in [2000, 4000] mV
    (rejects the misdecoded frames some files carry, where slots 0..7 hold
    protocol header words such as 0x4848 / 0x0066)
Exact duplicate rows (all fields except the leading pandas index) within a
day are dropped; frames are stably sorted by acqtime (the source has short
out-of-order bursts of re-sent frames).

Vehicle-day policy (else the day is dropped and listed):
  - at least MIN_FRAMES valid frames
  - at least MIN_DISTINCT distinct mV values
  - the most common mV value covers < MAX_TOP_SHARE of the day's values
    (rejects near-constant parked days)
"""
import argparse
import collections
import csv
import decimal
import hashlib
import io
import json
import os
import re
import sys
from array import array

SERIES_ID = "cell_voltage_mv_u16"
NCELL = 102
NFIELDS = 17
LO_MV, HI_MV = 2000, 4000
HEADER = ["", "acqtime", "soc", "total_voltage", "total_current", "max_temperature_value",
          "min_temperature_value", "chargeable_energy_storage_temperature_probe_values",
          "chargeable_energy_storage_temperature_probe_number", "cell_battery_voltage",
          "cell_battery_total", "battery_cell_voltage_highest_value",
          "battery_cell_voltage_lowest_value", "vehicle_status", "charge_state", "speed", "mileage"]
ROW_START = re.compile(r"\n(\d+),(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),")
TOKEN = re.compile(r"\d+(\.\d{0,3})?")


def to_mv(tok):
    """Exact millivolts. Returns (mv, exact). Plain tokens with <= 3 decimals
    are converted by string arithmetic; anything else (numpy switches a whole
    frame to scientific notation when garbage words widen its range) goes
    through Decimal and may be off the 1 mV lattice."""
    if TOKEN.fullmatch(tok):
        whole, _, frac = tok.partition(".")
        return int(whole) * 1000 + (int(frac.ljust(3, "0")) if frac else 0), True
    try:
        d = decimal.Decimal(tok) * 1000
    except decimal.InvalidOperation:
        raise SystemExit(f"FATAL: unparseable cell token {tok!r}")
    if not d.is_finite():
        raise SystemExit(f"FATAL: non-finite cell token {tok!r}")
    mv = int(d.to_integral_value(rounding=decimal.ROUND_HALF_EVEN))
    return mv, d == mv


def read_windows(path):
    out = []
    for line in open(path, encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        f = line.rstrip("\n").split("\t")
        out.append({"vehicle": int(f[0]), "file_name": f[1], "file_size": int(f[2]),
                    "lfs_sha256": f[3], "offset": int(f[4]), "length": int(f[5]),
                    "window_sha256": f[6]})
    return out


def window_rows(raw):
    text = raw.decode("ascii")
    starts = [m.start() + 1 for m in ROW_START.finditer(text)]
    if len(starts) < 3:
        raise SystemExit("FATAL: fewer than 3 row starts in window")
    body = text[starts[0]:starts[-1]]  # drop leading fragment and last (maybe cut) row
    return list(csv.reader(io.StringIO(body))), len(starts) - 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--windows", required=True)
    ap.add_argument("--min-frames", type=int, required=True)
    ap.add_argument("--min-distinct", type=int, required=True)
    ap.add_argument("--max-top-share", type=float, required=True)
    a = ap.parse_args()
    if sys.byteorder != "little":
        raise SystemExit("FATAL: this builder assumes a little-endian host")

    root = a.data_root
    dl = os.path.join(root, "downloads", a.dataset_id, "windows")
    sdir = os.path.join(root, "samples", a.dataset_id, SERIES_ID)
    idir = os.path.join(root, "index", a.dataset_id)
    fdir = os.path.join(root, "filtered", a.dataset_id)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sdir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sdir, name))

    index_rows, dropped_days, per_vehicle = [], [], []
    totals = collections.Counter()
    for w in read_windows(a.windows):
        path = os.path.join(dl, f"vehicle{w['vehicle']}.window.csv")
        raw = open(path, "rb").read()
        if len(raw) != w["length"]:
            raise SystemExit(f"FATAL: {path} has {len(raw)} bytes, expected {w['length']}")
        rows, nstarts = window_rows(raw)
        if len(rows) != nstarts:
            raise SystemExit(f"FATAL: vehicle{w['vehicle']}: csv rows {len(rows)} != row starts {nstarts}")
        vt = collections.Counter(rows=len(rows))
        first_date, last_date = rows[0][1][:10], rows[-1][1][:10]
        days = collections.OrderedDict()
        for r in rows:
            if len(r) != NFIELDS:
                vt["drop_field_count"] += 1
                continue
            if r[9] == "" and r[10] == "":
                vt["drop_blank_row"] += 1
                continue
            toks = r[9].strip().lstrip("[").rstrip("]").split()
            if r[10] != "102.0" or len(toks) != NCELL:
                vt["drop_cell_count"] += 1
                continue
            conv = [to_mv(t) for t in toks]
            mv = [v for v, _ in conv]
            if any(v != 0 and not (LO_MV <= v <= HI_MV) for v in mv):
                vt["drop_out_of_range_frame"] += 1
                continue
            if not all(ex for _, ex in conv):
                raise SystemExit(f"FATAL: in-range frame off the 1 mV lattice at {r[1]}: {r[9][:80]!r}")
            if any(not TOKEN.fullmatch(t) for t in toks):
                vt["kept_frame_nonplain_tokens"] += 1
            date = r[1][:10]
            if date in (first_date, last_date):
                vt["drop_edge_day_frame"] += 1
                continue
            days.setdefault(date, []).append((r[1], tuple(r[1:]), mv))
            vt["valid_interior_frames"] += 1
        for date, frames in days.items():
            seen, kept = set(), []
            for ts, key, mv in frames:
                if key in seen:
                    vt["drop_duplicate_row"] += 1
                    continue
                seen.add(key)
                kept.append((ts, mv))
            out_of_order = sum(1 for i in range(1, len(kept)) if kept[i][0] < kept[i - 1][0])
            kept.sort(key=lambda x: x[0])  # stable
            vals = array("H", (v for _, mv in kept for v in mv))
            cnt = collections.Counter(vals)
            top_v, top_n = cnt.most_common(1)[0]
            share = top_n / len(vals)
            reason = None
            if len(kept) < a.min_frames:
                reason = f"frames<{a.min_frames}"
            elif len(cnt) < a.min_distinct:
                reason = f"distinct<{a.min_distinct}"
            elif share >= a.max_top_share:
                reason = f"top_share>={a.max_top_share}"
            if reason:
                dropped_days.append({"vehicle": w["vehicle"], "date": date, "frames": len(kept),
                                     "distinct": len(cnt), "top_share": round(share, 4), "reason": reason})
                vt["dropped_days"] += 1
                continue
            name = f"vehicle{w['vehicle']}_{date}.bin"
            spath = os.path.join(sdir, name)
            data = vals.tobytes()
            with open(spath, "wb") as fh:
                fh.write(data)
            nz = [v for v in vals if v]
            index_rows.append({
                "dataset_id": a.dataset_id, "series_id": SERIES_ID,
                "sample_path": os.path.relpath(spath, root),
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(data), "value_count": len(vals),
                "vehicle": w["vehicle"], "date": date, "frame_count": len(kept),
                "cells_per_frame": NCELL, "first_acqtime": kept[0][0], "last_acqtime": kept[-1][0],
                "out_of_order_frames": out_of_order, "zero_count": len(vals) - len(nz),
                "min_nonzero_mv": min(nz) if nz else 0, "max_mv": max(vals),
                "distinct_values": len(cnt), "top_value": top_v, "top_share": round(share, 6),
                "sha256": hashlib.sha256(data).hexdigest(),
                "source_file": w["file_name"], "source_window_offset": w["offset"],
            })
            vt["kept_days"] += 1
            vt["kept_frames"] += len(kept)
        per_vehicle.append({"vehicle": w["vehicle"], "first_date": first_date,
                            "last_date": last_date, **vt})
        totals.update(vt)
        print(f"vehicle{w['vehicle']} rows={len(rows)} window_dates={first_date}..{last_date} "
              f"kept_days={vt['kept_days']} dropped_days={vt['dropped_days']} "
              f"out_of_range={vt['drop_out_of_range_frame']} blank={vt['drop_blank_row']}", flush=True)

    index_rows.sort(key=lambda r: (r["vehicle"], r["date"]))
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(fdir, "dropped_days.tsv"), "w", encoding="utf-8") as fh:
        fh.write("vehicle\tdate\tframes\tdistinct\ttop_share\treason\n")
        for d in dropped_days:
            fh.write(f"{d['vehicle']}\t{d['date']}\t{d['frames']}\t{d['distinct']}\t{d['top_share']}\t{d['reason']}\n")
    vc = sorted(r["value_count"] for r in index_rows)
    stats = {
        "samples": len(index_rows), "total_values": sum(vc),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "vehicles_with_samples": len({r["vehicle"] for r in index_rows}),
        "median_values": vc[len(vc) // 2] if vc else 0, "min_values": vc[0] if vc else 0,
        "max_values": vc[-1] if vc else 0,
        "zero_values": sum(r["zero_count"] for r in index_rows),
        "totals": dict(totals), "per_vehicle": per_vehicle,
        "policy": {"min_frames": a.min_frames, "min_distinct": a.min_distinct,
                   "max_top_share": a.max_top_share, "valid_mv": [LO_MV, HI_MV], "missing_mv": 0},
    }
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in stats.items() if k not in ("per_vehicle",)}, sort_keys=True))
    if not index_rows:
        raise SystemExit("FATAL: no samples kept")


if __name__ == "__main__":
    main()
