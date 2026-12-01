#!/usr/bin/env python3
"""MESSENGER NS event-mode EDR (NS_EVT): plan, check and build.

Pure standard library. Subcommands:

  plan   build sources.tsv from index/index.tab, the volume MD5 manifest
         messns_1001_200430.md5 and the 2011-2015 month directory listings
         (discover.sh only)
  check  validate downloaded .dat/.lbl/.fmt files (download.sh)
  build  decode every row into little-endian uint16 samples (build.sh)

Row layout (label/ns_evt.fmt, 1538-byte fixed records, big-endian):
  MET u32 (START_BYTE 1), ORBIT_NUMBER u16 (5), EVT_MODE_LEN u16 (7),
  EVT_MODE_TTSP 255 x u16 (9), EVT_MODE_BPP 255 x u16 (519),
  EVT_MODE_BPS 255 x u16 (1029).
Only items [0:EVT_MODE_LEN] of the three arrays carry events; the FMT says
the remaining items "do not contain valid data and will default to 0".
"""
import argparse
import csv
import datetime
import hashlib
import json
import os
import re
import struct
import sys
from array import array

DATASET_ID = "nasa_pds_messenger_ns_event_pulse_heights_u16"
ROW_BYTES = 1538
N_ITEMS = 255
HEADER = struct.Struct(">IHH")
VOLUME_ROOT = "https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-grns-2-ns-rawdata-v1/"
DATA_ROOT = VOLUME_ROOT + "messns_1001/data/"
FMT_URL = VOLUME_ROOT + "messns_1001/label/ns_evt.fmt"

SERIES = [
    # (series_id, role, array index in the row payload after the 8-byte header)
    ("ns_evt_bpp_prompt_pulse_height_u16", "primary", 1),
    ("ns_evt_bps_capture_pulse_height_u16", "primary", 2),
    ("ns_evt_ttsp_time_to_second_pulse_u16", "auxiliary", 0),
]

# Selection window: Mercury orbit with the NS operating, from the first full
# day after the post-MOI off period (catalog: operations resume 23 Mar 2011,
# DOY 082) to the day before the last (partial) day 30 Apr 2015 (DOY 120).
FIRST_DAY = datetime.date(2011, 3, 24)
LAST_DAY = datetime.date(2015, 4, 29)
STRIDE = 6  # every 6th eligible day, starting with the first

# Days with a documented NS off / high-voltage-off / safing interval in the
# data set catalog document/mess_ns_edr_ds.txt ("Data Set Overview" operation
# notes). (start, end, pad): pad = 1 also drops the neighbouring days for
# energetic-particle safings (and safings without a stated cause), whose
# backgrounds are elevated; pad = 0 for thrusting-maneuver HV-off periods.
EXCLUDED_INTERVALS = [
    ("2011-05-24", "2011-06-03", 0),  # NS off, first long eclipse
    ("2011-06-15", "2011-06-15", 0),  # HV off, maneuver
    ("2011-07-26", "2011-07-26", 0),
    ("2011-09-07", "2011-09-07", 0),
    ("2011-10-24", "2011-10-24", 0),
    ("2011-12-05", "2011-12-05", 0),
    ("2012-03-02", "2012-03-03", 0),
    ("2012-03-07", "2012-03-12", 1),  # large SPE, sensors safed
    ("2012-04-16", "2012-04-21", 0),  # HV off, 12 h -> 8 h orbit change
    ("2012-09-20", "2012-09-24", 1),  # BP safe mode, energetic particle event
    ("2013-03-16", "2013-03-16", 1),
    ("2013-04-24", "2013-04-25", 1),  # safe mode, energetic particles
    ("2013-05-02", "2013-05-02", 1),
    ("2013-05-21", "2013-05-21", 1),
    ("2013-06-21", "2013-06-24", 1),
    ("2013-08-19", "2013-08-22", 1),
    ("2013-10-25", "2013-10-25", 1),  # HV off, cause not stated
    ("2013-10-28", "2013-10-29", 1),
    ("2013-11-05", "2013-11-05", 1),
    ("2013-12-14", "2013-12-14", 1),
    ("2013-12-26", "2013-12-31", 1),
    ("2014-01-25", "2014-01-25", 1),
    ("2014-06-17", "2014-06-17", 0),  # HV off, maneuver
    ("2014-09-12", "2014-09-12", 0),
    ("2014-09-28", "2014-09-28", 0),
    ("2014-10-24", "2014-10-24", 0),
    ("2015-01-21", "2015-01-21", 0),
]

MIN_EVENTS_PER_DAY = 1000  # a day sample with fewer valid events is dropped (listed)
BPP_WRAP_FLOOR = 0xFF00  # BPP words >= 65280: rare near-full-scale tail (see README)
BPS_LIMIT = 1000  # observed capture-energy limit; values above are counted, not altered

SOURCES_FIELDS = [
    "ordinal", "date", "year", "doy", "mission_phase", "dat_url", "dat_bytes", "dat_md5",
    "lbl_url", "lbl_bytes", "lbl_md5", "rows",
]

FMT_COLUMNS = [
    # name, start_byte, bytes, items
    ("MET", 1, 4, None),
    ("ORBIT_NUMBER", 5, 2, None),
    ("EVT_MODE_LEN", 7, 2, None),
    ("EVT_MODE_TTSP", 9, 510, 255),
    ("EVT_MODE_BPP", 519, 510, 255),
    ("EVT_MODE_BPS", 1029, 510, 255),
]


def die(msg):
    raise SystemExit(f"ERROR: {msg}")


def excluded_days():
    out = set()
    for a, b, pad in EXCLUDED_INTERVALS:
        d0 = datetime.date.fromisoformat(a) - datetime.timedelta(days=pad)
        d1 = datetime.date.fromisoformat(b) + datetime.timedelta(days=pad)
        d = d0
        while d <= d1:
            out.add(d)
            d += datetime.timedelta(days=1)
    return out


def eligible_days():
    ex = excluded_days()
    d = FIRST_DAY
    out = []
    while d <= LAST_DAY:
        if d not in ex:
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


# Selected days removed after the stride (so the other selected days keep their
# positions): 2013-01-09 is the first day after the 2013-01-08 spacecraft MET
# reset (label SPACECRAFT_CLOCK_START_COUNT "2/13604", clock partition 1 -> 2);
# every one of its 3536 rows carries ORBIT_NUMBER = 0, so the product cannot be
# attributed to a Mercury orbit and fails the ORBIT_NUMBER > 0 rule. The next
# selected day, 2013-01-15, has valid orbits (1618-1621).
POST_SELECTION_DROPS = {
    datetime.date(2013, 1, 9): "first day after the 2013-01-08 MET reset; all rows ORBIT_NUMBER = 0",
}


def selected_days():
    return [d for d in eligible_days()[::STRIDE] if d not in POST_SELECTION_DROPS]


def stem_for(d):
    return "ns_evt%04d%03dzzz" % (d.year, d.timetuple().tm_yday)


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_sources(path):
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    if [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
        die("sources.tsv ordinals are not 1..N")
    return rows


# ---------------------------------------------------------------- plan

def cmd_plan(args):
    sizes = {}
    for p in args.listing:
        text = open(p, encoding="latin-1").read()
        for s, href in re.findall(r"\s(\d+) <A HREF=\"([^\"]+)\"", text):
            sizes[href.rsplit("/", 1)[-1].lower()] = (int(s), "https://pds-geosciences.wustl.edu" + href)
    md5 = {}
    for line in open(args.md5, encoding="latin-1"):
        parts = line.split()
        if len(parts) == 2:
            md5[parts[1].replace("\\", "/").lower()] = parts[0].lower()
    phase = {}
    for line in open(args.index, encoding="latin-1"):
        f = [x.strip().strip('"').strip() for x in line.split(",")]
        if len(f) > 9 and f[8] == "NS_EVENTS":
            phase[f[1].rsplit("/", 1)[-1][:16].lower()] = f[2]
    out = []
    for d in selected_days():
        stem = stem_for(d)
        rec = {"ordinal": len(out) + 1, "date": d.isoformat(), "year": d.year,
               "doy": d.timetuple().tm_yday, "mission_phase": phase.get(stem, "")}
        if not rec["mission_phase"].startswith("MERCURY ORBIT"):
            die(f"{stem}: index mission phase {rec['mission_phase']!r}")
        month = d.strftime("%B").lower()
        for kind in ("dat", "lbl"):
            name = f"{stem}.{kind}"
            if name not in sizes:
                die(f"{name} missing from listings")
            size, url = sizes[name]
            want = f"{DATA_ROOT}{d.year}/{month}/{name}"
            if url != want:
                die(f"unexpected URL {url} (want {want})")
            key = f"messns_1001/data/{d.year}/{month}/{name}"
            if key not in md5:
                die(f"{key} missing from volume MD5 manifest")
            rec[f"{kind}_url"], rec[f"{kind}_bytes"], rec[f"{kind}_md5"] = url, size, md5[key]
        if rec["dat_bytes"] % ROW_BYTES or rec["dat_bytes"] == 0:
            die(f"{stem}: size {rec['dat_bytes']} not a positive multiple of {ROW_BYTES}")
        rec["rows"] = rec["dat_bytes"] // ROW_BYTES
        out.append(rec)
    fmt_md5 = md5.get("messns_1001/label/ns_evt.fmt")
    with open(args.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, SOURCES_FIELDS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    total = sum(r["dat_bytes"] + r["lbl_bytes"] for r in out)
    print(f"plan: eligible={len(eligible_days())} selected={len(out)} bytes={total} "
          f"rows={sum(r['rows'] for r in out)} fmt_md5={fmt_md5}")


# ---------------------------------------------------------------- check

def parse_label(text):
    kv = {}
    for line in text.splitlines():
        m = re.match(r"\s*(\^?[A-Z_]+)\s*=\s*(.*?)\s*$", line)
        if m and m.group(1) not in kv:
            kv[m.group(1)] = m.group(2).strip().strip('"').strip()
    return kv


def check_label(path, rec):
    kv = parse_label(open(path, encoding="latin-1").read())
    stem = stem_for(datetime.date.fromisoformat(rec["date"])).upper()
    want = {
        "RECORD_TYPE": "FIXED_LENGTH",
        "RECORD_BYTES": str(ROW_BYTES),
        "FILE_RECORDS": rec["rows"],
        "ROWS": rec["rows"],
        "ROW_BYTES": str(ROW_BYTES),
        "COLUMNS": "6",
        "INTERCHANGE_FORMAT": "BINARY",
        "STANDARD_DATA_PRODUCT_ID": "NS_EVENTS",
        "DATA_SET_ID": "MESS-E/V/H-GRNS-2-NS-RAWDATA-V1.0",
        "^STRUCTURE": "NS_EVT.FMT",
        "^TABLE": stem + ".DAT",
        "PRODUCT_ID": stem + "_DAT",
    }
    for k, v in want.items():
        if kv.get(k, "").upper() != str(v).upper():
            die(f"{path}: label {k}={kv.get(k)!r}, expected {v!r}")
    if not kv.get("MISSION_PHASE_NAME", "").upper().startswith("MERCURY ORBIT"):
        die(f"{path}: MISSION_PHASE_NAME={kv.get('MISSION_PHASE_NAME')!r}")
    return kv


def check_fmt(path):
    text = open(path, encoding="latin-1").read()
    objs = re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT", text, re.S)
    got = []
    for o in objs:
        kv = parse_label(o)
        if kv.get("DATA_TYPE") != "MSB_UNSIGNED_INTEGER":
            die(f"fmt: {kv.get('NAME')} DATA_TYPE {kv.get('DATA_TYPE')}")
        items = int(kv["ITEMS"]) if "ITEMS" in kv else None
        if items is not None and kv.get("ITEM_BYTES") != "2":
            die(f"fmt: {kv.get('NAME')} ITEM_BYTES {kv.get('ITEM_BYTES')}")
        got.append((kv["NAME"], int(kv["START_BYTE"]), int(kv["BYTES"]), items))
    if got != FMT_COLUMNS:
        die(f"fmt column layout changed: {got}")


def cmd_check(args):
    rows = read_sources(args.sources)
    check_fmt(os.path.join(args.download_dir, "ns_evt.fmt"))
    for rec in rows:
        for kind in ("dat", "lbl"):
            p = os.path.join(args.download_dir, rec[f"{kind}_url"].rsplit("/", 1)[-1])
            if os.path.getsize(p) != int(rec[f"{kind}_bytes"]):
                die(f"{p}: size mismatch")
            if args.md5 and md5_file(p) != rec[f"{kind}_md5"]:
                die(f"{p}: md5 mismatch")
        check_label(os.path.join(args.download_dir, rec["lbl_url"].rsplit("/", 1)[-1]), rec)
        dat = os.path.join(args.download_dir, rec["dat_url"].rsplit("/", 1)[-1])
        with open(dat, "rb") as f:
            head = f.read(ROW_BYTES)
        met, orbit, n = HEADER.unpack_from(head, 0)
        if orbit == 0 or n > N_ITEMS:
            die(f"{dat}: first row orbit={orbit} evt_mode_len={n}")
    print(f"check: ok products={len(rows)} md5={'yes' if args.md5 else 'no'}")


# ---------------------------------------------------------------- build

def decode_product(path, nrows):
    """Return (lists of arrays per payload index, per-day stats). Fatal on structure."""
    data = open(path, "rb").read()
    if len(data) != nrows * ROW_BYTES:
        die(f"{path}: {len(data)} bytes, expected {nrows} rows of {ROW_BYTES}")
    out = [array("H"), array("H"), array("H")]
    little = sys.byteorder == "little"
    orbits = []
    rows_with_events = 0
    full_rows = 0
    for i in range(nrows):
        off = i * ROW_BYTES
        met, orbit, n = HEADER.unpack_from(data, off)
        if orbit == 0:
            die(f"{path}: row {i} ORBIT_NUMBER == 0 (not Mercury orbit)")
        if n > N_ITEMS:
            die(f"{path}: row {i} EVT_MODE_LEN {n} > {N_ITEMS}")
        orbits.append(orbit)
        a = array("H")
        a.frombytes(data[off + 8: off + ROW_BYTES])
        if little:
            a.byteswap()
        for k in range(3):
            base = k * N_ITEMS
            if any(a[base + n: base + N_ITEMS]):
                die(f"{path}: row {i} array {k} has non-zero padding beyond EVT_MODE_LEN={n}")
            if n:
                out[k].extend(a[base: base + n])
        if n:
            rows_with_events += 1
        if n == N_ITEMS:
            full_rows += 1
    stats = {"rows": nrows, "rows_with_events": rows_with_events, "rows_full_255": full_rows,
             "orbit_first": orbits[0] if orbits else None, "orbit_last": orbits[-1] if orbits else None,
             "orbit_min": min(orbits) if orbits else None, "orbit_max": max(orbits) if orbits else None}
    return out, stats


def median(a):
    s = sorted(a)
    return s[len(s) // 2] if s else None


def cmd_build(args):
    rows = read_sources(args.sources)
    root = os.path.abspath(args.data_root)
    samples_root = os.path.join(root, "samples", DATASET_ID)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    for sid, _, _ in SERIES:
        sd = os.path.join(samples_root, sid)
        os.makedirs(sd, exist_ok=True)
        for name in os.listdir(sd):
            if name.endswith(".bin"):
                os.remove(os.path.join(sd, name))
    index = []
    dropped = []
    totals = {sid: [0, 0] for sid, _, _ in SERIES}
    summary_days = []
    for rec in rows:
        stem = rec["dat_url"].rsplit("/", 1)[-1][:-4]
        arrs, st = decode_product(os.path.join(args.download_dir, stem + ".dat"), int(rec["rows"]))
        nev = len(arrs[0])
        day = {"product": stem, "date": rec["date"], "events": nev, **st}
        if nev < MIN_EVENTS_PER_DAY:
            dropped.append({**day, "reason": f"events<{MIN_EVENTS_PER_DAY}"})
            print(f"drop {stem} events={nev}")
            continue
        if len(set(arrs[1])) == 1 or len(set(arrs[2])) == 1:
            dropped.append({**day, "reason": "constant_primary"})
            print(f"drop {stem} constant primary")
            continue
        ttsp_med = median(arrs[0])
        day["ttsp_median"] = ttsp_med
        for sid, role, k in SERIES:
            a = arrs[k]
            out = array("H", a)
            if sys.byteorder != "little":
                out.byteswap()
            rel = f"samples/{DATASET_ID}/{sid}/{stem}.bin"
            with open(os.path.join(root, rel), "wb") as f:
                f.write(out.tobytes())
            vals = a  # stored uint16 values (native order in memory)
            row = {
                "dataset_id": DATASET_ID, "series_id": sid, "role": role, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": 2 * len(a), "value_count": len(a),
                "source_product": stem, "source_url": rec["dat_url"], "date": rec["date"],
                "mission_phase": rec["mission_phase"], "rows": st["rows"],
                "rows_with_events": st["rows_with_events"], "rows_full_255": st["rows_full_255"],
                "orbit_min": st["orbit_min"], "orbit_max": st["orbit_max"],
                "min": min(vals), "max": max(vals), "distinct_values": len(set(vals)),
                "day_ttsp_median": ttsp_med,
            }
            if k == 1:
                row["count_ge_65280"] = sum(1 for v in vals if v >= BPP_WRAP_FLOOR)
                row["count_5500_to_65279"] = sum(1 for v in vals if 5500 <= v < BPP_WRAP_FLOOR)
                day["bpp_count_ge_65280"] = row["count_ge_65280"]
            if k == 2:
                row["count_gt_1000"] = sum(1 for v in vals if v > BPS_LIMIT)
                day["bps_count_gt_1000"] = row["count_gt_1000"]
            index.append(row)
            totals[sid][0] += 1
            totals[sid][1] += 2 * len(a)
        summary_days.append(day)
        print(f"built {stem} rows={st['rows']} events={nev} ttsp_median={ttsp_med} "
              f"bpp_ge_65280={day['bpp_count_ge_65280']} bps_gt_1000={day['bps_count_gt_1000']}")
    with open(args.index, "w", encoding="utf-8") as f:
        for r in index:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID, "products": len(rows), "kept_days": len(summary_days),
        "dropped": dropped, "series_totals": {k: {"sample_count": v[0], "total_size_bytes": v[1]}
                                              for k, v in totals.items()},
        "bpp_count_ge_65280_total": sum(d["bpp_count_ge_65280"] for d in summary_days),
        "bps_count_gt_1000_total": sum(d["bps_count_gt_1000"] for d in summary_days),
        "events_total": sum(d["events"] for d in summary_days),
        "days_ttsp_median_gt_40": [d["product"] for d in summary_days if d["ttsp_median"] > 40],
        "days": summary_days,
    }
    with open(args.stats, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    for k, v in totals.items():
        print(f"series {k}: sample_count={v[0]} total_size_bytes={v[1]}")
    print(f"dropped={len(dropped)} events_total={summary['events_total']} "
          f"bpp_ge_65280={summary['bpp_count_ge_65280_total']} bps_gt_1000={summary['bps_count_gt_1000_total']} "
          f"ttsp_median_gt_40_days={len(summary['days_ttsp_median_gt_40'])}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--index", required=True)
    p.add_argument("--md5", required=True)
    p.add_argument("--listing", action="append", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check")
    p.add_argument("--sources", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--md5", action="store_true")
    p = sub.add_parser("build")
    p.add_argument("--sources", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    {"plan": cmd_plan, "check": cmd_check, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
