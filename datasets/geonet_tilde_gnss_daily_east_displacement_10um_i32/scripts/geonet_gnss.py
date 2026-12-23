#!/usr/bin/env python3
"""GeoNet Tilde GNSS daily east displacement (displacement/1d/east) -> int32 LE, 10 um units.

Subcommands:
  selftest                         synthetic round-trip of the parser
  select --summary S --out T       pick stations from /v4/dataSummary/gnss JSON (discover.sh)
  check --path P --station X       semantic validation of one downloaded CSV (download.sh)
  build ...                        emit samples + index + filtered/stations.tsv (build.sh)

Pure standard library. One sample per pinned station: every non-empty 'value'
of the Tilde CSV (2000-01-01 .. 2026-12-01 inclusive) in date order,
v = Decimal(value) * 100000 (must be an exact integer inside int32), packed '<i'.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import struct
import sys
from decimal import Decimal, InvalidOperation

DATASET_ID = "geonet_tilde_gnss_daily_east_displacement_10um_i32"
SERIES_ID = "east_displacement_10um_i32"
HEADER = ["domain", "station", "name", "sensorCode", "method", "aspect", "timestamp",
          "value", "valueUnit", "error", "errorUnit", "qualityControl"]
START_DATE = "2000-01-01"
END_DATE = "2026-12-01"
MIN_SUMMARY_RECORDS = 1000   # station-selection threshold on the summary recordCount (discover)
MIN_VALUES = 1000            # keep threshold on realized non-empty values inside the window (build)
EXCLUDE_LOCALITY_WORD = "landslide"  # dataSummary stationLocality marks landslide-monitoring sites (discover)
SCALE = Decimal(100000)
I32_MIN, I32_MAX = -2**31, 2**31 - 1
I16_MIN, I16_MAX = -32768, 32767
STATION_RE = re.compile(r"^[A-Z0-9]{4}$")
TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})Z$")
VALUE_RE = re.compile(r"^-?\d+\.\d+$")
STATION_COLS = ["station", "summary_east_records", "summary_earliest", "summary_latest",
                "content_length", "sha256", "rows", "url"]
API = "https://tilde.geonet.org.nz/v4/data/gnss/{s}/displacement/-/1d/east/" + START_DATE + "/" + END_DATE


def parse_csv_bytes(raw, station):
    """Parse one Tilde CSV payload. Returns (values:list[int], stats:dict). Raises ValueError."""
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as e:
        raise ValueError("non-ASCII payload: %s" % e)
    rdr = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(rdr)
    except StopIteration:
        raise ValueError("empty payload")
    if header != HEADER:
        raise ValueError("bad header %r" % (",".join(header)[:120],))
    values = []
    st = {"rows": 0, "empty_values": 0, "qc_nonempty": 0, "error_empty": 0,
          "time_not_1159": 0, "first_date": "", "last_date": "", "empty_dates": []}
    prev_date = None
    for lineno, row in enumerate(rdr, start=2):
        if len(row) != len(HEADER):
            raise ValueError("line %d has %d fields" % (lineno, len(row)))
        dom, sta, name, sc, meth, asp, ts, val, vu, err, eu, qc = row
        if (dom, sta, name, sc, meth, asp) != ("gnss", station, "displacement", "nil", "1d", "east"):
            raise ValueError("line %d unexpected series key %r" % (lineno, row[:6]))
        m = TS_RE.match(ts)
        if not m:
            raise ValueError("line %d bad timestamp %r" % (lineno, ts))
        date, tod = m.group(1), m.group(2)
        if not (START_DATE <= date <= END_DATE):
            raise ValueError("line %d date %s outside pinned window" % (lineno, date))
        if prev_date is not None and date <= prev_date:
            raise ValueError("line %d date %s not strictly after %s (duplicate/backward)" % (lineno, date, prev_date))
        prev_date = date
        if tod != "11:59:00":
            st["time_not_1159"] += 1
        st["rows"] += 1
        if not st["first_date"]:
            st["first_date"] = date
        st["last_date"] = date
        if qc:
            st["qc_nonempty"] += 1
        if err == "":
            st["error_empty"] += 1
        if val == "":
            st["empty_values"] += 1
            st["empty_dates"].append(date)
            continue
        if vu != "m":
            raise ValueError("line %d valueUnit %r != 'm'" % (lineno, vu))
        if not VALUE_RE.match(val):
            raise ValueError("line %d bad value %r" % (lineno, val))
        try:
            d = Decimal(val) * SCALE
        except InvalidOperation:
            raise ValueError("line %d undecodable value %r" % (lineno, val))
        if d != d.to_integral_value():
            raise ValueError("line %d value %r not on the 1e-5 m lattice" % (lineno, val))
        v = int(d)
        if not (I32_MIN <= v <= I32_MAX):
            raise ValueError("line %d value %r outside int32" % (lineno, val))
        values.append(v)
    return values, st


def data_root(repo_root, data_dir):
    return data_dir if os.path.isabs(data_dir) else os.path.join(repo_root, data_dir)


def read_stations(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != STATION_COLS:
            raise SystemExit("unexpected stations.tsv header %r" % header)
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) != len(STATION_COLS):
                raise SystemExit("bad stations.tsv row %r" % line)
            r = dict(zip(STATION_COLS, parts))
            if not STATION_RE.match(r["station"]) or r["url"] != API.format(s=r["station"]):
                raise SystemExit("unexpected station/url in stations.tsv: %r" % line)
            rows.append(r)
    names = [r["station"] for r in rows]
    if names != sorted(names) or len(set(names)) != len(names):
        raise SystemExit("stations.tsv must be sorted and unique")
    return rows


def local_csv(droot, station):
    return os.path.join(droot, "downloads", DATASET_ID, "csv", "%s.csv" % station)


def cmd_select(a):
    with open(a.summary, encoding="utf-8") as f:
        d = json.load(f)
    g = d["domain"]["gnss"]
    agg = g["names"]["displacement"]["methods"]["1d"]["aspects"]["east"]
    out = []
    for s in sorted(g["stations"]):
        sv = g["stations"][s]
        if set(sv["sensorCodes"]) != {"nil"}:
            raise SystemExit("station %s has unexpected sensorCodes %r" % (s, list(sv["sensorCodes"])))
        e = (sv["sensorCodes"]["nil"].get("names", {}).get("displacement", {}).get("methods", {})
             .get("1d", {}).get("aspects", {}).get("east"))
        if not e:
            continue
        if e["recordCount"] >= MIN_SUMMARY_RECORDS and e["earliestRecord"][:10] <= END_DATE:
            loc = sv.get("stationLocality", "")
            if EXCLUDE_LOCALITY_WORD in loc.lower():
                # Landslide-monitoring site (slope movement, up to metres/yr at FOX1):
                # a different physical regime from tectonic/volcanic ground motion.
                print("select: exclude %s (stationLocality %r)" % (s, loc), file=sys.stderr)
                continue
            if not STATION_RE.match(s):
                raise SystemExit("unexpected station code %r" % s)
            out.append((s, e["recordCount"], e["earliestRecord"][:10], e["latestRecord"][:10]))
    with open(a.out, "w", encoding="utf-8") as f:
        for r in out:
            f.write("%s\t%d\t%s\t%s\n" % r)
    print("select: summary stations=%d east_records=%d latest=%s selected=%d (recordCount>=%d)" % (
        len(g["stations"]), agg["recordCount"], agg["latestRecord"], len(out), MIN_SUMMARY_RECORDS),
        file=sys.stderr)


def cmd_check(a):
    with open(a.path, "rb") as f:
        raw = f.read()
    head = raw[:200].lstrip()
    if head[:1] in (b"{", b"[", b"<"):
        raise SystemExit("REJECT %s: JSON/HTML body instead of CSV: %r" % (a.station, head[:120]))
    try:
        values, st = parse_csv_bytes(raw, a.station)
    except ValueError as e:
        raise SystemExit("REJECT %s: %s" % (a.station, e))
    if st["rows"] == 0:
        raise SystemExit("REJECT %s: CSV has no data rows" % a.station)
    if a.expect_rows and int(a.expect_rows) != st["rows"]:
        raise SystemExit("REJECT %s: rows %d != pinned %s (GeoNet reprocessed? rerun discover.sh)" % (
            a.station, st["rows"], a.expect_rows))
    print("check_ok %s rows=%d values=%d empty=%d first=%s last=%s sha256=%s" % (
        a.station, st["rows"], len(values), st["empty_values"], st["first_date"], st["last_date"],
        hashlib.sha256(raw).hexdigest()))


def cmd_build(a):
    droot = data_root(a.repo_root, a.data_dir)
    rows = read_stations(a.stations)
    sdir = os.path.join(droot, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(droot, "index", DATASET_ID)
    fdir = os.path.join(droot, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sdir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sdir, name))
    index_lines = []
    table = ["\t".join(["station", "decision", "reason", "rows", "values", "empty_values", "qc_nonempty",
                        "time_not_1159", "first_date", "last_date", "min", "max", "outside_int16",
                        "csv_sha256", "sample_path"])]
    tot_vals = tot_bytes = 0
    empties = []
    for r in rows:
        p = local_csv(droot, r["station"])
        with open(p, "rb") as f:
            raw = f.read()
        csv_sha = hashlib.sha256(raw).hexdigest()
        if r["sha256"] and csv_sha != r["sha256"]:
            raise SystemExit("FATAL %s: local CSV sha256 %s != pinned %s" % (r["station"], csv_sha, r["sha256"]))
        values, st = parse_csv_bytes(raw, r["station"])
        if r["rows"] and int(r["rows"]) != st["rows"]:
            raise SystemExit("FATAL %s: rows %d != pinned %s" % (r["station"], st["rows"], r["rows"]))
        for dte in st["empty_dates"]:
            empties.append("%s\t%s" % (r["station"], dte))
        n = len(values)
        rel = ""
        lo = hi = out16 = ""
        if n >= MIN_VALUES:
            decision, reason = "keep", "ok"
            blob = struct.pack("<%di" % n, *values)
            stored = struct.unpack("<%di" % n, blob)
            lo, hi = min(stored), max(stored)
            if lo == hi:
                raise SystemExit("FATAL %s: constant series" % r["station"])
            out16 = sum(1 for v in stored if v < I16_MIN or v > I16_MAX)
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, "%s.bin" % r["station"])
            with open(os.path.join(droot, rel), "wb") as f:
                f.write(blob)
            index_lines.append(json.dumps({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(blob), "value_count": n,
                "station": r["station"], "first_date": st["first_date"], "last_date": st["last_date"],
                "unit": "1e-5 m (10 micrometres)", "min": lo, "max": hi,
                "values_outside_int16": out16,
                "source_url": r["url"], "source_csv_sha256": csv_sha,
                "sha256": hashlib.sha256(blob).hexdigest(),
            }, sort_keys=True))
            tot_vals += n
            tot_bytes += len(blob)
        else:
            decision, reason = "drop", "short(values=%d<%d)" % (n, MIN_VALUES)
        table.append("\t".join(str(x) for x in [
            r["station"], decision, reason, st["rows"], n, st["empty_values"], st["qc_nonempty"],
            st["time_not_1159"], st["first_date"], st["last_date"], lo, hi, out16, csv_sha, rel]))
        print("%s %s rows=%d values=%d empty=%d min=%s max=%s outside_int16=%s %s" % (
            decision, r["station"], st["rows"], n, st["empty_values"], lo, hi, out16, reason))
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as f:
        f.write("".join(line + "\n" for line in index_lines))
    with open(os.path.join(fdir, "stations.tsv"), "w", encoding="utf-8") as f:
        f.write("\n".join(table) + "\n")
    with open(os.path.join(fdir, "empty_values.tsv"), "w", encoding="utf-8") as f:
        f.write("station\tdate\n" + "".join(e + "\n" for e in empties))
    print("build summary: stations=%d kept=%d dropped=%d values=%d bytes=%d empty_values_dropped=%d" % (
        len(rows), len(index_lines), len(rows) - len(index_lines), tot_vals, tot_bytes, len(empties)))
    if not index_lines:
        raise SystemExit("no samples kept")


def cmd_selftest(_a):
    hdr = ",".join(HEADER)
    lines = [hdr,
             "gnss,AUCK,displacement,nil,1d,east,2000-01-01T11:59:00Z,-0.0573900,m,0.0026500,m,",
             "gnss,AUCK,displacement,nil,1d,east,2000-01-02T11:59:00Z,0.0000000,m,0.0026500,m,",
             "gnss,AUCK,displacement,nil,1d,east,2000-01-04T11:59:00Z,,m,,m,",
             "gnss,AUCK,displacement,nil,1d,east,2000-01-05T11:59:00Z,1.2345600,m,0.0020000,m,",
             "gnss,AUCK,displacement,nil,1d,east,2000-01-06T11:59:00Z,-21474.8364800,m,0.0020000,m,"]
    vals, st = parse_csv_bytes(("\n".join(lines) + "\n").encode(), "AUCK")
    assert vals == [-5739, 0, 123456, -2147483648], vals
    assert st["rows"] == 5 and st["empty_values"] == 1 and st["empty_dates"] == ["2000-01-04"], st
    blob = struct.pack("<%di" % len(vals), *vals)
    assert blob[:4] == (-5739).to_bytes(4, "little", signed=True)
    bad = [
        (lines[:2] + ["gnss,AUCK,displacement,nil,1d,east,2000-01-01T11:59:00Z,0.1,m,,m,"], "not strictly"),
        (lines[:1] + ["gnss,AUCK,displacement,nil,1d,east,2000-01-01T11:59:00Z,0.1234567,m,,m,"], "lattice"),
        (lines[:1] + ["gnss,AUCK,displacement,nil,1d,north,2000-01-01T11:59:00Z,0.1,m,,m,"], "series key"),
        (lines[:1] + ["gnss,AUCK,displacement,nil,1d,east,2000-01-01T11:59:00Z,0.1,mm,,m,"], "valueUnit"),
        (lines[:1] + ["gnss,AUCK,displacement,nil,1d,east,2026-12-02T11:59:00Z,0.1,m,,m,"], "window"),
        (lines[:1] + ["gnss,AUCK,displacement,nil,1d,east,2000-01-01T11:59:00Z,21474.8364800,m,,m,"], "int32"),
        (["timestamp,value"] + lines[1:2], "header"),
    ]
    for blines, msg in bad:
        try:
            parse_csv_bytes(("\n".join(blines) + "\n").encode(), "AUCK")
        except ValueError as e:
            assert msg in str(e), (msg, str(e))
        else:
            raise AssertionError("expected failure: " + msg)
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    s = sub.add_parser("select")
    s.add_argument("--summary", required=True)
    s.add_argument("--out", required=True)
    c = sub.add_parser("check")
    c.add_argument("--path", required=True)
    c.add_argument("--station", required=True)
    c.add_argument("--expect-rows", default="")
    b = sub.add_parser("build")
    b.add_argument("--repo-root", required=True)
    b.add_argument("--data-dir", required=True)
    b.add_argument("--stations", required=True)
    a = ap.parse_args()
    {"selftest": cmd_selftest, "select": cmd_select, "check": cmd_check, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
