#!/usr/bin/env python3
"""GeoNet DART raw bottom-pressure (tilde water-pressure, method=raw) -> float64 LE.

Subcommands:
  selftest                      synthetic round-trip of the parser and keep rule
  check-downloads ...           semantic validation of every pinned .csv.gz (download.sh)
  build ...                     emit samples + index + filtered/files.tsv (build.sh)

Pure standard library. One sample per pinned station x sensorcode x month CSV:
float(value) of every non-empty 'value' field, in file order, packed '<d'.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
import re
import struct
import sys
import tempfile

DATASET_ID = "geonet_dart_bpr_raw_water_pressure_kpa_f64"
SERIES_ID = "water_pressure_raw_kpa_f64"
HEADER = "timestamp,value,error,qc_flags"
BUCKET = "https://geonet-open-data.s3-ap-southeast-2.amazonaws.com"

# Plausibility window for a seafloor DART BPR in NZ waters (about 1.9-6 km
# depth -> about 19,600-59,500 kPa observed); anything outside is a deck,
# descent/ascent or failed-sensor value.
PLAUSIBLE_MIN_KPA = 15000.0
PLAUSIBLE_MAX_KPA = 65000.0
# A full month at the seafloor spans tides plus noise (about 11-20 kPa observed);
# a larger range means a descent/recovery ramp or a sensor step.
MAX_MONTH_RANGE_KPA = 50.0
MIN_VALUES = 20000
# download.sh rejection: the payload must look like seafloor pressure at all.
CHECK_MIN_VALUES = 1000

TS_RE = re.compile(r"^(\d{4}-\d{2})-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
VALUE_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
SOURCE_COLS = ["station", "sensorcode", "month", "key", "size_bytes", "etag", "last_modified", "url"]


def ts_seconds(ts):
    # 'YYYY-MM-DDTHH:MM:SS[.f]Z' -> seconds within the month (day-of-month based);
    # only used for differences inside one calendar month.
    day = int(ts[8:10]); hh = int(ts[11:13]); mm = int(ts[14:16]); ss = float(ts[17:-1])
    return ((day * 24 + hh) * 60 + mm) * 60 + ss


def parse_csv_text(stream, month):
    """Parse one tilde CSV. Returns (values, stats). Raises ValueError on malformed input."""
    first = stream.readline()
    if first.rstrip("\r\n") != HEADER:
        raise ValueError("bad header %r" % first[:80])
    values = []
    st = {"rows": 0, "empty_values": 0, "error_nonempty": 0, "qc_nonempty": 0,
          "dup_ts": 0, "back_ts": 0, "gaps_over_15s": 0, "dt_15s": 0, "dt_other": 0}
    prev = None
    for lineno, line in enumerate(stream, start=2):
        line = line.rstrip("\r\n")
        if not line:
            raise ValueError("blank line %d" % lineno)
        parts = line.split(",")
        if len(parts) != 4:
            raise ValueError("line %d has %d fields" % (lineno, len(parts)))
        ts, val, err, qc = parts
        m = TS_RE.match(ts)
        if not m:
            raise ValueError("line %d bad timestamp %r" % (lineno, ts))
        if m.group(1) != month:
            raise ValueError("line %d timestamp %s outside file month %s" % (lineno, ts, month))
        st["rows"] += 1
        if err:
            st["error_nonempty"] += 1
        if qc:
            st["qc_nonempty"] += 1
        t = ts_seconds(ts)
        if prev is not None:
            d = t - prev
            if d == 0:
                st["dup_ts"] += 1
            elif d < 0:
                st["back_ts"] += 1
            elif d == 15:
                st["dt_15s"] += 1
            elif d > 15:
                st["gaps_over_15s"] += 1
                st["dt_other"] += 1
            else:
                st["dt_other"] += 1
        prev = t
        if val == "":
            st["empty_values"] += 1
            continue
        if not VALUE_RE.match(val):
            raise ValueError("line %d bad value %r" % (lineno, val))
        values.append(float(val))
    return values, st


def keep_decision(values):
    n = len(values)
    if n < MIN_VALUES:
        return "drop", "short_partial_month(n=%d<%d)" % (n, MIN_VALUES)
    lo = min(values); hi = max(values)
    bad = sum(1 for v in values if not (PLAUSIBLE_MIN_KPA <= v <= PLAUSIBLE_MAX_KPA))
    if bad:
        return "drop", "implausible_values(%d outside %.0f..%.0f kPa, min=%.6f)" % (
            bad, PLAUSIBLE_MIN_KPA, PLAUSIBLE_MAX_KPA, lo)
    if hi - lo > MAX_MONTH_RANGE_KPA:
        return "drop", "month_range_%.3f_kPa>%.0f(descent/recovery ramp or sensor step)" % (hi - lo, MAX_MONTH_RANGE_KPA)
    return "keep", "ok"


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != SOURCE_COLS:
            raise SystemExit("unexpected sources.tsv header %r" % header)
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) != len(SOURCE_COLS):
                raise SystemExit("bad sources.tsv row %r" % line)
            r = dict(zip(SOURCE_COLS, parts))
            expect = ("time-series/tilde/v1/domain=dart/station={s}/name=water-pressure/sensorcode={c}/method=raw/"
                      "aspect=nil/start={m}-01/dart.{s}.water-pressure.{c}.raw.nil.kPa.kPa.{m}-01T00:00:00Z.csv.gz").format(
                          s=r["station"], c=r["sensorcode"], m=r["month"])
            if r["key"] != expect or r["url"] != BUCKET + "/" + expect or r["sensorcode"] not in ("40", "41"):
                raise SystemExit("unexpected key/url/sensorcode in sources.tsv: %s" % r["key"])
            rows.append(r)
    rows.sort(key=lambda r: (r["station"], r["month"], r["sensorcode"]))
    return rows


def data_root(repo_root, data_dir):
    return data_dir if os.path.isabs(data_dir) else os.path.join(repo_root, data_dir)


def local_file(droot, r):
    return os.path.join(droot, "downloads", DATASET_ID, "csv", os.path.basename(r["key"]))


def load(path, month):
    with gzip.open(path, "rb") as g:
        text = io.TextIOWrapper(g, encoding="ascii", newline="")
        return parse_csv_text(text, month)


def cmd_check_downloads(a):
    droot = data_root(a.repo_root, a.data_dir)
    rows = read_sources(a.sources)
    checked = 0
    for r in rows:
        if a.only and os.path.basename(r["key"]) != a.only:
            continue
        p = local_file(droot, r)
        if a.path:
            p = a.path
        values, st = load(p, r["month"])
        if len(values) < CHECK_MIN_VALUES:
            raise SystemExit("REJECT %s: only %d values" % (r["key"], len(values)))
        s = sorted(values)
        med = s[len(s) // 2]
        inside = sum(1 for v in values if PLAUSIBLE_MIN_KPA <= v <= PLAUSIBLE_MAX_KPA)
        if not (PLAUSIBLE_MIN_KPA <= med <= PLAUSIBLE_MAX_KPA) or inside * 2 < len(values):
            raise SystemExit("REJECT %s: not seafloor pressure in kPa (median=%.6f, %d/%d inside %.0f..%.0f)" % (
                r["key"], med, inside, len(values), PLAUSIBLE_MIN_KPA, PLAUSIBLE_MAX_KPA))
        print("check_ok %s values=%d median=%.6f inside=%d" % (os.path.basename(r["key"]), len(values), med, inside))
        checked += 1
    if checked == 0:
        raise SystemExit("REJECT: no pinned object matched --only %r" % a.only)
    print("check-downloads ok files=%d" % checked)


def cmd_build(a):
    droot = data_root(a.repo_root, a.data_dir)
    rows = read_sources(a.sources)
    sdir = os.path.join(droot, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(droot, "index", DATASET_ID)
    fdir = os.path.join(droot, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sdir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sdir, name))
    index_lines = []
    table = ["\t".join(["station", "sensorcode", "month", "decision", "reason", "rows", "values", "empty_values",
                        "error_nonempty", "qc_nonempty", "dup_ts", "back_ts", "gaps_over_15s", "dt_other",
                        "min_kpa", "max_kpa", "repeat_frac", "sample_path"])]
    tot_vals = tot_bytes = 0
    for r in rows:
        values, st = load(local_file(droot, r), r["month"])
        decision, reason = keep_decision(values)
        lo = min(values) if values else float("nan")
        hi = max(values) if values else float("nan")
        rep = (sum(1 for x, y in zip(values, values[1:]) if x == y) / (len(values) - 1)) if len(values) > 1 else 0.0
        rel = ""
        if decision == "keep":
            blob = struct.pack("<%dd" % len(values), *values)
            name = "%s_%s_%s.bin" % (r["station"], r["sensorcode"], r["month"])
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, name)
            with open(os.path.join(droot, rel), "wb") as f:
                f.write(blob)
            stored = struct.unpack("<%dd" % len(values), blob)
            index_lines.append(json.dumps({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": len(blob), "value_count": len(values),
                "station": r["station"], "sensorcode": r["sensorcode"], "month": r["month"],
                "source_key": r["key"], "source_etag": r["etag"],
                "min": min(stored), "max": max(stored),
                "sha256": hashlib.sha256(blob).hexdigest(),
            }, sort_keys=True))
            tot_vals += len(values); tot_bytes += len(blob)
        table.append("\t".join(str(x) for x in [
            r["station"], r["sensorcode"], r["month"], decision, reason, st["rows"], len(values), st["empty_values"],
            st["error_nonempty"], st["qc_nonempty"], st["dup_ts"], st["back_ts"], st["gaps_over_15s"], st["dt_other"],
            "%.6f" % lo, "%.6f" % hi, "%.4f" % rep, rel]))
        print("%s %s_%s_%s values=%d reason=%s" % (decision, r["station"], r["sensorcode"], r["month"], len(values), reason))
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as f:
        f.write("".join(line + "\n" for line in index_lines))
    with open(os.path.join(fdir, "files.tsv"), "w", encoding="utf-8") as f:
        f.write("\n".join(table) + "\n")
    print("build summary: files=%d kept=%d dropped=%d values=%d bytes=%d" % (
        len(rows), len(index_lines), len(rows) - len(index_lines), tot_vals, tot_bytes))
    if not index_lines:
        raise SystemExit("no samples kept")


def cmd_selftest(_a):
    rows = [HEADER,
            "2020-01-01T00:00:00Z,27157.656494,,",
            "2020-01-01T00:00:15Z,27157.656494,,",
            "2020-01-01T00:00:30Z,,,",
            "2020-01-01T00:00:45Z,27157.643946,,",
            "2020-01-01T00:01:30Z,27157.618849,,"]
    vals, st = parse_csv_text(io.StringIO("\n".join(rows) + "\n"), "2020-01")
    assert vals == [27157.656494, 27157.656494, 27157.643946, 27157.618849], vals
    assert st["empty_values"] == 1 and st["rows"] == 5 and st["gaps_over_15s"] == 1 and st["dt_15s"] == 3, st
    blob = struct.pack("<%dd" % len(vals), *vals)
    assert len(blob) == 32 and struct.unpack("<d", blob[:8])[0] == 27157.656494
    # gzip round-trip through the same loader path
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "t.csv.gz")
        with gzip.open(p, "wb") as g:
            g.write(("\n".join(rows) + "\n").encode("ascii"))
        v2, _ = load(p, "2020-01")
        assert v2 == vals
    for bad, why in [(["timestamp,value"], "header"),
                     ([HEADER, "2020-02-01T00:00:00Z,27157.6,,"], "month"),
                     ([HEADER, "2020-01-01T00:00:00Z,abc,,"], "value"),
                     ([HEADER, "2020-01-01T00:00:00Z,1.0,"], "fields")]:
        try:
            parse_csv_text(io.StringIO("\n".join(bad) + "\n"), "2020-01")
        except ValueError:
            pass
        else:
            raise AssertionError("malformed input accepted: " + why)
    base = [27150.0 + (i % 997) * 0.0125 for i in range(MIN_VALUES)]
    assert keep_decision(base) == ("keep", "ok")
    assert keep_decision(base[:MIN_VALUES - 1])[0] == "drop"
    assert keep_decision(base + [0.0])[0] == "drop"
    assert keep_decision(base + [27150.0 + 60.0])[0] == "drop"
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for name in ("check-downloads", "build"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
        if name == "check-downloads":
            p.add_argument("--only", default="", help="basename of one pinned object to check")
            p.add_argument("--path", default="", help="check this local path instead (with --only)")
    a = ap.parse_args()
    {"selftest": cmd_selftest, "check-downloads": cmd_check_downloads, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
