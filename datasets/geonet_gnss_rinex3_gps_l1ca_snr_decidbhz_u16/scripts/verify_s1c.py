#!/usr/bin/env python3
"""Independent verification for geonet_gnss_rinex3_gps_l1ca_snr_decidbhz_u16.

Does not import the build modules. For every row of sources.tsv it re-reads the
local .rnx.gz with its own RINEX 3 reader (whole-header token parsing of the G
obs-type list, epoch-block parsing, numeric lattice check via Decimal), makes the
keep/drop decision again, and for kept station-days byte-compares the
re-derived uint16 LE sample with the built one. It then checks the index rows,
segment table, station_days.tsv decisions, manifest totals and non-degeneracy.
"""
import argparse
import datetime
import decimal
import gzip
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "geonet_gnss_rinex3_gps_l1ca_snr_decidbhz_u16"
SERIES_ID = "gps_l1ca_s1c_decidbhz_u16"
RECEIVERS = {"TRIMBLE NETR9", "TRIMBLE ALLOY"}
MIN_VALUES, MIN_PRNS = 10000, 8
LO, HI = 100, 700
MIN_DISTINCT = 50
TENTH = decimal.Decimal("0.1")


def fail(msg):
    print("FATAL: " + msg)
    sys.exit(1)


def rederive(path, year, doy):
    """Return (decision, per_prn) using an independent reader."""
    with gzip.open(path, "rt", encoding="ascii", errors="replace", newline="") as fh:
        text = fh.read()
    lines = [l[:-1] if l.endswith("\r") else l for l in text.split("\n")]
    if lines and lines[-1] == "":
        lines.pop()
    try:
        end = next(i for i, l in enumerate(lines) if l[60:].rstrip() == "END OF HEADER")
    except StopIteration:
        return "drop_structure", {}
    hdr = {}
    g_tokens, in_g = [], False
    for l in lines[:end]:
        lab = l[60:].rstrip()
        hdr.setdefault(lab, l[:60])
        if lab == "SYS / # / OBS TYPES":
            if l[0] == "G":
                in_g = True
                g_n = int(l[1:6])
                g_tokens = l[6:60].split()
            elif l[0] == " " and in_g:
                g_tokens += l[6:60].split()
            else:
                in_g = False
    ver = hdr.get("RINEX VERSION / TYPE", "")
    if not (ver[:9].strip().startswith("3.0") and ver[20] == "O"):
        return "drop_structure", {}
    if hdr.get("REC # / TYPE / VERS", " " * 60)[20:40].strip() not in RECEIVERS:
        return "drop_structure", {}
    if hdr.get("SIGNAL STRENGTH UNIT", "").strip() != "DBHZ":
        return "drop_structure", {}
    if "S1C" not in g_tokens or len(g_tokens) != g_n:
        return "drop_structure", {}
    iv = hdr.get("INTERVAL")
    if iv is None or decimal.Decimal(iv.split()[0]) != decimal.Decimal(30):
        return "drop_structure", {}
    k = g_tokens.index("S1C")
    width = 3 + 16 * len(g_tokens)
    day = datetime.date(year, 1, 1) + datetime.timedelta(doy - 1)
    seen = set()
    last = -1
    per = {}
    i = end + 1
    n = len(lines)
    while i < n:
        e = lines[i]
        if not e.startswith(">"):
            return "drop_structure", {}
        f = e[1:].split()
        flag, cnt = int(e[31]), int(e[32:35])
        block = lines[i + 1:i + 1 + cnt]
        if len(block) != cnt:
            return "drop_structure", {}
        i += 1 + cnt
        if flag > 1:
            continue
        sec_d = decimal.Decimal(f[5])
        if datetime.date(int(f[0]), int(f[1]), int(f[2])) != day:
            continue
        if sec_d != sec_d.to_integral_value():
            continue
        t = int(f[3]) * 3600 + int(f[4]) * 60 + int(sec_d)
        if t % 30 or t <= last:
            continue
        last = t
        for r in block:
            if not r.startswith("G"):
                continue
            fld = r.ljust(width)[3 + 16 * k:3 + 16 * k + 14].strip()
            if not fld:
                continue
            try:
                d = decimal.Decimal(fld)
            except decimal.InvalidOperation:
                return "drop_value_malformed", {}
            if d.as_tuple().exponent != -3:
                return "drop_value_malformed", {}
            if d % TENTH != 0:
                return "drop_value_offlattice", {}
            code = int(d * 10)
            if not (LO <= code <= HI):
                return "drop_value_range", {}
            per.setdefault(int(r[1:3]), []).append(code)
    total = sum(len(v) for v in per.values())
    if total < MIN_VALUES:
        return "drop_few_values", per
    if len(per) < MIN_PRNS:
        return "drop_few_prns", per
    return "keep", per


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = a.data_dir if os.path.isabs(a.data_dir) else os.path.join(a.repo_root, a.data_dir)
    with open(os.path.join(a.recipe_dir, "manifest.toml"), "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare series %s exactly once" % SERIES_ID)
    series = series[0]
    with open(os.path.join(a.recipe_dir, "sources.tsv")) as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(cols, l.rstrip("\n").split("\t"))) for l in fh]
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path)]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    segs = {}
    for l in open(os.path.join(root, "filtered", DATASET_ID, "segments.jsonl")):
        r = json.loads(l)
        segs[r["sample_path"]] = r["segments"]
    decisions = {}
    with open(os.path.join(root, "filtered", DATASET_ID, "station_days.tsv")) as fh:
        dc = fh.readline().rstrip("\n").split("\t")
        for l in fh:
            d = dict(zip(dc, l.rstrip("\n").split("\t")))
            decisions[(d["year"], d["doy"], d["station"])] = d["decision"]
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {os.path.join("samples", DATASET_ID, SERIES_ID, n)
               for n in os.listdir(out_dir) if n.endswith(".bin")}
    if on_disk != set(by_path):
        fail("sample files on disk (%d) != index rows (%d)" % (len(on_disk), len(by_path)))

    kept = 0
    tally = {}
    total_vals = total_bytes = 0
    stations = set()
    for s in sources:
        y, dy, st = s["year"], s["doy"], s["station"]
        path = os.path.join(root, "downloads", DATASET_ID, "obs", y, dy, os.path.basename(s["key"]))
        if os.path.getsize(path) != int(s["size_bytes"]):
            fail("size mismatch %s" % path)
        dec, per = rederive(path, int(y), int(dy))
        tally[dec] = tally.get(dec, 0) + 1
        built = decisions.get((y, dy, st))
        if built is None:
            fail("no build decision for %s %s %s" % (y, dy, st))
        if dec != built.split(":")[0]:
            fail("decision mismatch %s%s_%s: verify=%s build=%s" % (y, dy, st, dec, built))
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, "%s%s_%s.bin" % (y, dy, st))
        if dec != "keep":
            if rel in by_path:
                fail("dropped station-day has a sample: %s" % rel)
            continue
        prns = sorted(per)
        vals = [v for p in prns for v in per[p]]
        blob = struct.pack("<%dH" % len(vals), *vals)
        with open(os.path.join(root, rel), "rb") as fh:
            got = fh.read()
        if got != blob:
            fail("re-derived bytes differ for %s" % rel)
        r = by_path.get(rel)
        if r is None:
            fail("kept station-day missing from index: %s" % rel)
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                  "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                  "sample_size_bytes": len(blob), "value_count": len(vals),
                  "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(blob).hexdigest(),
                  "gps_prns": len(prns), "source_key": s["key"]}
        for key, v in expect.items():
            if r.get(key) != v:
                fail("index field %s for %s: %r != %r" % (key, rel, r.get(key), v))
        off, exp_seg = 0, []
        for p in prns:
            exp_seg.append({"prn": "G%02d" % p, "offset": off, "count": len(per[p])})
            off += len(per[p])
        if segs.get(rel) != exp_seg:
            fail("segment table mismatch for %s" % rel)
        # non-degeneracy
        if len(set(vals)) < MIN_DISTINCT:
            fail("degenerate sample %s: only %d distinct values" % (rel, len(set(vals))))
        if max(vals) - min(vals) < 100:
            fail("degenerate sample %s: range %d..%d" % (rel, min(vals), max(vals)))
        if max(vals) <= 255:
            fail("sample %s never leaves the u8 range" % rel)
        kept += 1
        stations.add(st)
        total_vals += len(vals)
        total_bytes += len(blob)
    if kept != len(index):
        fail("kept %d != index rows %d" % (kept, len(index)))
    if series["sample_count"] != kept or series["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %s/%s != realized %d/%d"
             % (series["sample_count"], series["total_size_bytes"], kept, total_bytes))
    if len(decisions) != len(sources):
        fail("station_days.tsv rows %d != sources %d" % (len(decisions), len(sources)))
    counts = sorted(r["value_count"] for r in index)
    median = counts[len(counts) // 2]
    if total_vals < 10000 or median < 1000:
        fail("below floor: values=%d median=%d" % (total_vals, median))
    print("decisions", json.dumps(tally, sort_keys=True))
    print("verify ok samples=%d stations=%d values=%d bytes=%d median_values=%d"
          % (kept, len(stations), total_vals, total_bytes, median))


if __name__ == "__main__":
    main()
