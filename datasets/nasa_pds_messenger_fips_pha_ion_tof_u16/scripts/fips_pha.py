#!/usr/bin/env python3
"""MESSENGER EPPS/FIPS PHA EDR helper: plan, pin, check, build.

Pure standard library. Subcommands:
  plan   month listings -> selected day list (discover.sh only)
  pin    selected day list + fetched labels + CHECKSUM.TXT -> sources.tsv
  check  validate downloaded DAT/LBL/FMT files against sources.tsv
  build  decode TIME_OF_FLIGHT of every row, emit one LE uint16 sample per day
"""
import argparse
import array
import collections
import csv
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "nasa_pds_messenger_fips_pha_ion_tof_u16"
SERIES_ID = "fips_pha_time_of_flight_u16"
BASE = "https://pds-ppi.igpp.ucla.edu/data/MESS-E_V_H_SW-EPPS-2-FIPS-RAWDATA-V2.0"
DATA_BASE = BASE + "/DATA/FIPS_PHA"
ROW_BYTES = 38
TOF_OFFSET = 22          # START_BYTE 23 (1-based)
TOF_MAX = 2047           # 11-bit TOF code
NA_SENTINEL = 9999
FIRST_DAY = (2011, 84)   # first daily product after Mercury orbit insertion (2011-03-18, DOY 077)
MIN_LISTED_BYTES = 100 * 1024
STRIDE = 12
MIN_EVENTS = 1000

# Expected FIPS_PHA.FMT layout: name, start_byte, bytes, data_type
FMT_LAYOUT = [
    ("MET", 1, 4), ("FIPS_SCANTYPE", 5, 2), ("PRIORITY_DECIMATION", 7, 4),
    ("STEP_NUM", 11, 4), ("X", 15, 4), ("Y", 19, 4), ("TIME_OF_FLIGHT", 23, 4),
    ("WEDGE", 27, 4), ("STRIP", 31, 4), ("ZIGZAG", 35, 4),
]
SOURCE_COLUMNS = ["ordinal", "date", "year", "doy", "month_dir", "dat_url", "dat_bytes", "dat_md5",
                  "lbl_url", "lbl_bytes", "lbl_md5", "rows", "mission_phase"]

LISTING_RE = re.compile(r'href="(FIPP_P(\d{4})(\d{3})EDR_V1\.DAT)">.*?</a>\s+\S+ \S+\s+([0-9.]+)([KMG]?)\s')
URL_RE = re.compile(re.escape(DATA_BASE) + r"/(20\d\d)/(\d{3}_\d{3}_[A-Z]{3})/FIPP_P(20\d\d)(\d{3})EDR_V1\.(DAT|LBL)")


def die(msg):
    raise SystemExit(f"ERROR: {msg}")


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_label(text):
    """Flat PDS3 KEY = VALUE parse (first occurrence wins, quotes stripped)."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*\^?([A-Z_]+)\s*=\s*(.*?)\s*$", line)
        if m:
            key = ("^" if line.lstrip().startswith("^") else "") + m.group(1)
            out.setdefault(key, m.group(2).strip().strip('"').strip())
    return out


def parse_fmt(text):
    cols = []
    for block in re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT\s*=\s*COLUMN", text, re.S):
        kv = dict(re.findall(r"^\s*([A-Z_]+)\s*=\s*([^\n]*)$", block, re.M))
        cols.append((kv["NAME"].strip(), int(kv["START_BYTE"]), int(kv["BYTES"]), kv["DATA_TYPE"].strip()))
    return cols


def check_fmt(path):
    cols = parse_fmt(open(path, encoding="latin-1").read())
    got = [(n, s, b) for n, s, b, _ in cols]
    if got != FMT_LAYOUT:
        die(f"FIPS_PHA.FMT layout changed: {got}")
    if any(t != "MSB_UNSIGNED_INTEGER" for *_, t in cols):
        die("FIPS_PHA.FMT data types changed")
    if sum(b for _, _, b in FMT_LAYOUT) != ROW_BYTES:
        die("row byte total mismatch")


def check_label(path, row):
    lab = parse_label(open(path, encoding="latin-1").read())
    rows = int(row["rows"])
    stem = f"FIPP_P{row['year']}{int(row['doy']):03d}EDR_V1"
    expect = {
        "RECORD_TYPE": "FIXED_LENGTH", "RECORD_BYTES": str(ROW_BYTES), "ROW_BYTES": str(ROW_BYTES),
        "FILE_RECORDS": str(rows), "ROWS": str(rows), "COLUMNS": "10", "INTERCHANGE_FORMAT": "BINARY",
        "INSTRUMENT_ID": "EPPS", "DATA_SET_ID": "MESS-E/V/H/SW-EPPS-2-FIPS-RAWDATA-V2.0",
        "STANDARD_DATA_PRODUCT_ID": "FIPS_PULSE_HEIGHT", "^TABLE": stem + ".DAT",
        "^STRUCTURE": "FIPS_PHA.FMT", "PRODUCT_ID": stem + "_DAT",
    }
    for k, v in expect.items():
        if lab.get(k) != v:
            die(f"{path}: label {k}={lab.get(k)!r}, expected {v!r}")
    if not lab.get("MISSION_PHASE_NAME", "").startswith("MERCURY ORBIT"):
        die(f"{path}: not a Mercury-orbit product ({lab.get('MISSION_PHASE_NAME')})")
    if lab["MISSION_PHASE_NAME"] != row["mission_phase"]:
        die(f"{path}: mission phase differs from sources.tsv")
    return lab


def load_sources(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t"))
    if not rows or list(rows[0].keys()) != SOURCE_COLUMNS:
        die("sources.tsv header changed")
    for i, r in enumerate(rows, 1):
        if int(r["ordinal"]) != i:
            die("sources.tsv ordinals not 1..N")
        for kind in ("dat", "lbl"):
            m = URL_RE.fullmatch(r[kind + "_url"])
            if not m or m.group(1) != r["year"] or m.group(3) != r["year"] or int(m.group(4)) != int(r["doy"]) \
                    or m.group(2) != r["month_dir"] or m.group(5) != kind.upper():
                die(f"bad URL {r[kind + '_url']}")
            if not re.fullmatch(r"[0-9a-f]{32}", r[kind + "_md5"]):
                die(f"bad md5 for {r['date']}")
        if int(r["dat_bytes"]) != ROW_BYTES * int(r["rows"]) or int(r["dat_bytes"]) < MIN_LISTED_BYTES:
            die(f"inconsistent dat size for {r['date']}")
        if (int(r["year"]), int(r["doy"])) < FIRST_DAY:
            die(f"pre-orbit day {r['date']}")
    return rows


# --------------------------------------------------------------------------- plan / pin

def cmd_plan(a):
    files = []
    for path in a.listing:
        month_dir = os.path.basename(path)[5:-5]  # YYYY_<dir>.html
        year = os.path.basename(path)[:4]
        for m in LISTING_RE.finditer(open(path, encoding="latin-1").read()):
            if m.group(2) != year:
                die(f"year mismatch in {path}")
            mult = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}[m.group(5)]
            files.append((int(m.group(2)), int(m.group(3)), month_dir, float(m.group(4)) * mult))
    files.sort()
    if len({(y, d) for y, d, *_ in files}) != len(files):
        die("duplicate day in listings")
    orbit = [f for f in files if (f[0], f[1]) >= FIRST_DAY]
    eligible = [f for f in orbit if f[3] >= MIN_LISTED_BYTES]
    chosen = eligible[::STRIDE]
    with open(a.out, "w", encoding="utf-8") as out:
        for y, d, md, _ in chosen:
            out.write(f"{y}\t{d:03d}\t{md}\n")
    print(f"listed={len(files)} orbit={len(orbit)} eligible={len(eligible)} chosen={len(chosen)} "
          f"listed_bytes_chosen~{sum(f[3] for f in chosen):.0f}")


def cmd_pin(a):
    import datetime
    sums = {}
    for line in open(a.checksum, encoding="latin-1"):
        parts = line.split()
        if len(parts) == 2:
            sums[parts[1].lstrip("./").upper()] = parts[0].lower()
    out_rows = []
    for i, line in enumerate(open(a.plan, encoding="utf-8"), 1):
        y, d, md = line.split()
        stem = f"FIPP_P{y}{d}EDR_V1"
        rel = f"DATA/FIPS_PHA/{y}/{md}/{stem}"
        lbl_path = os.path.join(a.labels, stem + ".LBL")
        lab = parse_label(open(lbl_path, encoding="latin-1").read())
        rows = int(lab["ROWS"])
        date = (datetime.date(int(y), 1, 1) + datetime.timedelta(days=int(d) - 1)).isoformat()
        rec = {
            "ordinal": i, "date": date, "year": y, "doy": int(d), "month_dir": md,
            "dat_url": f"{BASE}/{rel}.DAT", "dat_bytes": rows * ROW_BYTES, "dat_md5": sums[rel.upper() + ".DAT"],
            "lbl_url": f"{BASE}/{rel}.LBL", "lbl_bytes": os.path.getsize(lbl_path), "lbl_md5": sums[rel.upper() + ".LBL"],
            "rows": rows, "mission_phase": lab["MISSION_PHASE_NAME"],
        }
        if md5_file(lbl_path) != rec["lbl_md5"]:
            die(f"label md5 mismatch {stem}")
        check_label(lbl_path, {k: str(v) for k, v in rec.items()})
        out_rows.append(rec)
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SOURCE_COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out_rows)
    tot = sum(r["dat_bytes"] + r["lbl_bytes"] for r in out_rows)
    print(f"pinned products={len(out_rows)} bytes={tot} rows={sum(r['rows'] for r in out_rows)}")


# --------------------------------------------------------------------------- check / build

def cmd_check(a):
    rows = load_sources(a.sources)
    check_fmt(os.path.join(a.download_dir, "FIPS_PHA.FMT"))
    for r in rows:
        for kind in ("dat", "lbl"):
            p = os.path.join(a.download_dir, os.path.basename(r[kind + "_url"]))
            if not os.path.isfile(p) or os.path.getsize(p) != int(r[kind + "_bytes"]):
                die(f"missing or wrong-size {p}")
            if not a.skip_md5 and md5_file(p) != r[kind + "_md5"]:
                die(f"md5 mismatch {p}")
        check_label(os.path.join(a.download_dir, os.path.basename(r["lbl_url"])), r)
    print(f"check=ok products={len(rows)}")


def decode_tof(data):
    """TIME_OF_FLIGHT (>I at row offset 22) of every row, plus scan-type counts and MET order."""
    n = len(data) // ROW_BYTES
    if n * ROW_BYTES != len(data):
        die("partial row")
    tof = array.array("H")
    scan = collections.Counter()
    met_prev, met_back = -1, 0
    met_first = met_last = None
    for met, st, t in struct.iter_unpack(">IH16xI12x", data):
        if t > TOF_MAX:
            die(f"TIME_OF_FLIGHT {t} > {TOF_MAX}" + (" (NA sentinel)" if t == NA_SENTINEL else ""))
        tof.append(t)
        scan[st] += 1
        if met < met_prev:
            met_back += 1
        met_prev = met
        if met_first is None:
            met_first = met
        met_last = met
    return tof, scan, met_back, met_first, met_last


def cmd_build(a):
    rows = load_sources(a.sources)
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    index, dropped = [], []
    hist = [0] * (TOF_MAX + 1)
    scan_total = collections.Counter()
    for r in rows:
        name = os.path.basename(r["dat_url"])
        data = open(os.path.join(a.download_dir, name), "rb").read()
        if len(data) != int(r["dat_bytes"]):
            die(f"size changed {name}")
        tof, scan, met_back, met_first, met_last = decode_tof(data)
        if len(tof) != int(r["rows"]):
            die(f"row count mismatch {name}")
        distinct = len(set(tof))
        if len(tof) < MIN_EVENTS or distinct < 2:
            dropped.append({"date": r["date"], "events": len(tof), "distinct": distinct})
            continue
        c = collections.Counter(tof)
        for v, k in c.items():
            hist[v] += k
        scan_total.update(scan)
        stem = name[:-4]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin"
        out = array.array("H", tof)
        if sys.byteorder != "little":
            out.byteswap()
        with open(os.path.join(a.data_root, rel), "wb") as f:
            out.tofile(f)
        gt255 = sum(k for v, k in c.items() if v > 255)
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": 2 * len(tof), "value_count": len(tof),
            "source_file": name, "date": r["date"], "mission_phase": r["mission_phase"],
            "min": min(tof), "max": max(tof), "distinct_values": distinct,
            "top_value_fraction": round(c.most_common(1)[0][1] / len(tof), 6),
            "fraction_gt_255": round(gt255 / len(tof), 6),
            "scan_type_counts": {str(k): v for k, v in sorted(scan.items())},
            "met_first": met_first, "met_last": met_last, "met_backsteps": met_back,
        })
        print(f"{r['date']} {stem} events={len(tof)} max={max(tof)} gt255={gt255 / len(tof):.4f} scan={dict(scan)}")
    with open(a.index, "w", encoding="utf-8") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(hist)
    nz = [v for v in range(TOF_MAX + 1) if hist[v]]
    cum, q = 0, {}
    for v in range(TOF_MAX + 1):
        cum += hist[v]
        for p in (0.01, 0.1, 0.5, 0.9, 0.99):
            if p not in q and cum >= p * total:
                q[p] = v
    summary = {
        "samples": len(index), "dropped": dropped, "values": total, "bytes": 2 * total,
        "min": nz[0], "max": nz[-1], "distinct_values": len(nz),
        "fraction_gt_255": round(sum(hist[256:]) / total, 6),
        "quantiles": {str(p): v for p, v in q.items()},
        "scan_type_counts": {str(k): v for k, v in sorted(scan_total.items())},
        "median_sample_values": sorted(r["value_count"] for r in index)[len(index) // 2],
    }
    json.dump(summary, open(a.stats, "w"), indent=1, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan"); p.add_argument("--listing", action="append", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("pin"); p.add_argument("--plan", required=True); p.add_argument("--labels", required=True)
    p.add_argument("--checksum", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("check"); p.add_argument("--sources", required=True); p.add_argument("--download-dir", required=True)
    p.add_argument("--skip-md5", action="store_true")
    p = sub.add_parser("build"); p.add_argument("--sources", required=True); p.add_argument("--download-dir", required=True)
    p.add_argument("--index", required=True); p.add_argument("--stats", required=True); p.add_argument("--data-root", required=True)
    a = ap.parse_args()
    {"plan": cmd_plan, "pin": cmd_pin, "check": cmd_check, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
