#!/usr/bin/env python3
"""Validate and build BRO GLD seriesAsCsv dossiers into int16 mm samples.

Subcommands
  validate --sources S --csv-dir D --manifest-out M
      Structural check of every downloaded seriesAsCsv file; writes
      bro_id/size/sha256/rows to M. Fails on any missing or invalid file.
  check-one FILE BRO_ID
      Quick structural check of one file (used by download.sh); exit 0/1.
  build --sources S --data-root R
      Emit one little-endian int16 sample per qualifying dossier plus the
      sample index and build statistics.

Per-dossier rule (verify_gld.py re-derives it independently):
  1. rows = data lines of seriesAsCsv/<bro_id> (header fixed, 9 columns);
     keep column 4 'Beoordeelde Waarde [m]' (fully assessed tier only) where
     it is non-empty and column 5 'Beoordeelde Opmerking' != 'afgekeurd'.
  2. value string -> integer millimetres exactly (integer part * 1000 +
     fraction padded to 3 digits); a non-zero 4th+ decimal excludes the
     dossier (sub_mm_precision).
  3. stable sort by epoch-ms timestamp, drop repeated timestamps (keep first).
  4. cadence trim: keep value i iff the gap to its previous or next assessed
     value is 45..75 minutes inclusive (hourly logger regime); 1-minute
     campaigns, 15-minute stretches and daily / twice-monthly manual series
     are dropped.
  5. dossier qualifies iff kept >= 8000, kept >= 50% of the assessed values,
     every kept mm value is within -32768..32767 (else excluded, never
     clipped), no aligned block of 168 consecutive kept values (one week,
     blocks start at index 0, 168, 336, ...) consists only of multiples of
     10 mm (a 1 cm resolution segment: older loggers / migrated history; such
     dossiers are excluded so every sample is on the native 1 mm lattice),
     its most frequent value covers < 80% of kept values and it has >= 10
     distinct values.
  6. a dossier whose int16 bytes equal an earlier (lower bro_id) dossier's
     sample is dropped as a double registration.
"""
import argparse
import collections
import csv
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "bro_gld_groundwater_level_logger_mm_i16"
SERIES_ID = "gld_assessed_groundwater_head_hourly_mm_i16"
HEADER = ("Tijdstip,Voorlopige Waarde [m],Voorlopige Opmerking,Beoordeelde Waarde [m],"
          "Beoordeelde Opmerking,Controle Waarde [m],Controle Opmerking,Onbekend Waarde [m],"
          "Onbekend Opmerking")
NCOL = 9
COL_TIME, COL_VALUE, COL_COMMENT = 0, 3, 4
GAP_MIN_MS, GAP_MAX_MS = 45 * 60_000, 75 * 60_000
MIN_KEPT = 8000
MIN_HOURLY_FRACTION = 0.5
MAX_TOP_SHARE = 0.8
MIN_DISTINCT = 10
CM_BLOCK = 168  # one week of hourly values
VALUE_RE = re.compile(r"^(-?)(\d+)(?:\.(\d+))?$")
TIME_RE = re.compile(r"^-?\d{1,14}$")


def read_sources(path):
    with open(path) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        rows = [dict(zip(hdr, line.rstrip("\n").split("\t"))) for line in f if line.strip()]
    return rows


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_file(path):
    """Return (ok, rows, reason)."""
    try:
        with open(path, "r", encoding="utf-8", newline="") as f:
            first = f.readline().rstrip("\r\n")
            if first.lstrip("\ufeff") != HEADER:
                return False, 0, "bad_header:" + first[:120]
            n = 0
            last = None
            for row in csv.reader(f):
                if not row:
                    continue
                if len(row) != NCOL or not TIME_RE.match(row[0]):
                    return False, n, "bad_row:%r" % (row[:4],)
                n += 1
                last = row
    except (OSError, UnicodeDecodeError) as e:
        return False, 0, "read_error:%s" % e
    if n == 0 or last is None:
        return False, 0, "no_rows"
    return True, n, ""


def to_mm(s):
    m = VALUE_RE.match(s)
    if not m:
        raise ValueError("non-numeric value %r" % s)
    sign, ip, fp = m.group(1), m.group(2), m.group(3) or ""
    if len(fp) > 3:
        if fp[3:].strip("0"):
            return None  # sub-millimetre precision
        fp = fp[:3]
    v = int(ip) * 1000 + int(fp.ljust(3, "0"))
    return -v if sign else v


def derive(path):
    """Apply steps 1-5; return (values_or_None, stats)."""
    st = collections.Counter()
    recs = []
    with open(path, "r", encoding="utf-8", newline="") as f:
        f.readline()
        for idx, row in enumerate(csv.reader(f)):
            if not row:
                continue
            st["rows"] += 1
            val = row[COL_VALUE]
            if val == "":
                continue
            st["assessed_rows"] += 1
            if row[COL_COMMENT] == "afgekeurd":
                st["dropped_afgekeurd"] += 1
                continue
            mm = to_mm(val)
            if mm is None:
                st["sub_mm_values"] += 1
                continue
            recs.append((int(row[COL_TIME]), idx, mm))
    if st["sub_mm_values"]:
        return None, dict(st, reason="sub_mm_precision")
    recs.sort()
    ded = []
    for t, _, mm in recs:
        if ded and ded[-1][0] == t:
            st["dropped_duplicate_time"] += 1
            continue
        ded.append((t, mm))
    n = len(ded)
    st["assessed_unique"] = n
    kept = []
    for i in range(n):
        ok = False
        if i > 0 and GAP_MIN_MS <= ded[i][0] - ded[i - 1][0] <= GAP_MAX_MS:
            ok = True
        if i + 1 < n and GAP_MIN_MS <= ded[i + 1][0] - ded[i][0] <= GAP_MAX_MS:
            ok = True
        if ok:
            kept.append(ded[i])
    st["kept"] = len(kept)
    st["dropped_non_hourly"] = n - len(kept)
    stats = dict(st)
    if kept:
        stats["first_ms"], stats["last_ms"] = kept[0][0], kept[-1][0]
    vals = [v for _, v in kept]
    if len(vals) < MIN_KEPT:
        return None, dict(stats, reason="too_few_hourly_values")
    if len(vals) < MIN_HOURLY_FRACTION * n:
        return None, dict(stats, reason="hourly_not_dominant")
    if min(vals) < -32768 or max(vals) > 32767:
        return None, dict(stats, reason="out_of_int16_range", min_mm=min(vals), max_mm=max(vals))
    for b in range(0, len(vals) - CM_BLOCK + 1, CM_BLOCK):
        if all(v % 10 == 0 for v in vals[b:b + CM_BLOCK]):
            return None, dict(stats, reason="cm_lattice_segment", block_start=b)
    cnt = collections.Counter(vals)
    top = cnt.most_common(1)[0][1] / len(vals)
    stats["top_share"] = round(top, 6)
    stats["distinct"] = len(cnt)
    if top >= MAX_TOP_SHARE:
        return None, dict(stats, reason="dominant_value")
    if len(cnt) < MIN_DISTINCT:
        return None, dict(stats, reason="too_few_distinct")
    return vals, stats


def read_unavailable(path):
    if not path or not os.path.exists(path):
        return set()
    with open(path) as f:
        return {line.split("\t")[0] for line in f if line.strip()}


def cmd_validate(a):
    rows = read_sources(a.sources)
    unavailable = read_unavailable(a.unavailable)
    bad = 0
    with open(a.manifest_out + ".part", "w") as out:
        out.write("bro_id\tsize_bytes\tsha256\tdata_rows\n")
        for r in rows:
            p = os.path.join(a.csv_dir, r["bro_id"] + ".csv")
            if r["bro_id"] in unavailable:
                continue
            if not os.path.exists(p):
                print("missing", r["bro_id"], file=sys.stderr)
                bad += 1
                continue
            ok, n, why = check_file(p)
            if not ok:
                print("invalid", r["bro_id"], why, file=sys.stderr)
                bad += 1
                continue
            out.write("%s\t%d\t%s\t%d\n" % (r["bro_id"], os.path.getsize(p), sha256_file(p), n))
    if bad:
        sys.exit("%d dossier files missing or invalid" % bad)
    os.replace(a.manifest_out + ".part", a.manifest_out)
    print("validated %d dossier files (%d unavailable upstream)" % (len(rows) - len(unavailable), len(unavailable)))


def cmd_check_one(a):
    ok, n, why = check_file(a.file)
    if not ok:
        print(why, file=sys.stderr)
    sys.exit(0 if ok else 1)


def cmd_build(a):
    root = a.data_root
    csv_dir = os.path.join(root, "downloads", DATASET_ID, "series")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith(".bin"):
            os.remove(os.path.join(out_dir, fn))
    rows = sorted(read_sources(a.sources), key=lambda r: r["bro_id"])
    unavailable = read_unavailable(os.path.join(root, "downloads", DATASET_ID, "unavailable.tsv"))
    seen = {}
    per = {}
    reasons = collections.Counter()
    index = []
    for r in rows:
        bro = r["bro_id"]
        if bro in unavailable:
            reasons["unavailable_upstream"] += 1
            per[bro] = {"reason": "unavailable_upstream"}
            continue
        vals, st = derive(os.path.join(csv_dir, bro + ".csv"))
        if vals is None:
            reasons[st["reason"]] += 1
            per[bro] = st
            continue
        blob = struct.pack("<%dh" % len(vals), *vals)
        h = hashlib.sha256(blob).hexdigest()
        if h in seen:
            st["reason"] = "duplicate_of:" + seen[h]
            reasons["duplicate_dossier"] += 1
            per[bro] = st
            continue
        seen[h] = bro
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, bro + ".bin")
        with open(os.path.join(root, rel), "wb") as f:
            f.write(blob)
        st["reason"] = "kept"
        per[bro] = st
        reasons["kept"] += 1
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(blob), "value_count": len(vals),
            "bro_id": bro, "delivery_accountable_party": r["party"],
            "first_time_ms": st["first_ms"], "last_time_ms": st["last_ms"],
            "min_value": min(vals), "max_value": max(vals), "sha256": h,
        })
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    total_vals = sum(r["value_count"] for r in index)
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    summary = {"dossiers_pinned": len(rows), "samples": len(index), "values": total_vals,
               "bytes": total_bytes, "outcomes": dict(reasons),
               "parties": len({r["delivery_accountable_party"] for r in index})}
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump({"summary": summary, "per_dossier": per}, f, indent=1, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))
    if not index:
        sys.exit("no qualifying dossiers")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--sources", required=True)
    v.add_argument("--csv-dir", required=True)
    v.add_argument("--manifest-out", required=True)
    v.add_argument("--unavailable", default="")
    c = sub.add_parser("check-one")
    c.add_argument("file")
    c.add_argument("bro_id")
    b = sub.add_parser("build")
    b.add_argument("--sources", required=True)
    b.add_argument("--data-root", required=True)
    a = ap.parse_args()
    {"validate": cmd_validate, "check-one": cmd_check_one, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
