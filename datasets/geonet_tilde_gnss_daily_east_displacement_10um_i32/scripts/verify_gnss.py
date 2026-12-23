#!/usr/bin/env python3
"""Independent verifier for geonet_tilde_gnss_daily_east_displacement_10um_i32.

Re-reads every pinned station CSV with a second parser (plain line splitting
and integer arithmetic on the decimal digits, no csv module and no Decimal),
re-applies the same policy as the builder (empty values dropped, everything
else malformed is fatal, keep stations with >= 1000 values), and checks:
byte equality of every sample, the index rows (fields, min/max from the stored
int32, sha256), the station keep/drop set, the manifest totals, pinned CSV
sha256/rows when present, and non-degeneracy. Prints a width report
(per-sample min/max and how many values/samples leave the int16 range).
"""
import argparse
import array
import hashlib
import json
import os
import sys
import tomllib

DATASET_ID = "geonet_tilde_gnss_daily_east_displacement_10um_i32"
SERIES_ID = "east_displacement_10um_i32"
HEADER = "domain,station,name,sensorCode,method,aspect,timestamp,value,valueUnit,error,errorUnit,qualityControl"
WINDOW = ("2000-01-01", "2026-12-01")
MIN_VALUES = 1000
MIN_DISTINCT = 100
MIN_RANGE = 100  # 1 mm


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def lattice_int(s):
    """'-0.0573900' -> -5739 ; requires digits after the 5th decimal to be zero."""
    neg = s.startswith("-")
    body = s[1:] if neg else s
    if body.count(".") != 1:
        raise ValueError(s)
    ip, fp = body.split(".")
    if not ip.isdigit() or not fp.isdigit():
        raise ValueError(s)
    fp5, rest = (fp + "00000")[:5], fp[5:]
    if rest.strip("0"):
        raise ValueError("off-lattice " + s)
    v = int(ip) * 100000 + int(fp5)
    return -v if neg else v


def parse(path, station):
    with open(path, "rb") as f:
        raw = f.read()
    lines = raw.decode("ascii").splitlines()
    if not lines or lines[0] != HEADER:
        fail("%s: header mismatch" % station)
    prefix = "gnss,%s,displacement,nil,1d,east," % station
    out = []
    prev = ""
    for i, ln in enumerate(lines[1:], start=2):
        if not ln.startswith(prefix):
            fail("%s line %d: unexpected series key" % (station, i))
        f = ln[len(prefix):].split(",")
        if len(f) != 6:
            fail("%s line %d: field count" % (station, i))
        ts, val, unit = f[0], f[1], f[2]
        if len(ts) != 20 or ts[10] != "T" or ts[-1] != "Z":
            fail("%s line %d: timestamp %r" % (station, i, ts))
        d = ts[:10]
        if not (WINDOW[0] <= d <= WINDOW[1]) or d <= prev:
            fail("%s line %d: date %s outside window or not increasing" % (station, i, d))
        prev = d
        if val == "":
            continue
        if unit != "m":
            fail("%s line %d: unit %r" % (station, i, unit))
        try:
            v = lattice_int(val)
        except ValueError as e:
            fail("%s line %d: %s" % (station, i, e))
        if not (-2**31 <= v < 2**31):
            fail("%s line %d: outside int32" % (station, i))
        out.append(v)
    return raw, len(lines) - 1, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    droot = a.data_dir if os.path.isabs(a.data_dir) else os.path.join(a.repo_root, a.data_dir)

    with open(os.path.join(a.recipe_dir, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series %s" % SERIES_ID)
    ser = prim[0]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("int", 32, "little"):
        fail("manifest series type")

    stations = []
    with open(os.path.join(a.recipe_dir, "stations.tsv"), encoding="utf-8") as f:
        cols = f.readline().rstrip("\n").split("\t")
        for line in f:
            stations.append(dict(zip(cols, line.rstrip("\n").split("\t"))))

    with open(os.path.join(a.recipe_dir, "excluded_stations.tsv"), encoding="utf-8") as f:
        f.readline()
        excluded = [line.split("\t")[0] for line in f if line.strip()]
    if not excluded or any("landslide" not in line.lower() for line in
                           open(os.path.join(a.recipe_dir, "excluded_stations.tsv"), encoding="utf-8").readlines()[1:]):
        fail("excluded_stations.tsv must list landslide-monitoring stations only")
    clash = sorted(set(excluded) & {s["station"] for s in stations})
    if clash:
        fail("excluded landslide stations present in stations.tsv: %s" % clash)

    idx_path = os.path.join(droot, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as f:
        index = [json.loads(l) for l in f if l.strip()]
    by_station = {r["station"]: r for r in index}
    if len(by_station) != len(index):
        fail("duplicate stations in index")
    if set(excluded) & set(by_station):
        fail("excluded landslide stations present in index")

    sdir = os.path.join(droot, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(n for n in os.listdir(sdir) if n.endswith(".bin"))

    kept = []
    tot_vals = tot_bytes = 0
    width_rows = []
    for st in stations:
        name = st["station"]
        raw, nrows, vals = parse(os.path.join(droot, "downloads", DATASET_ID, "csv", name + ".csv"), name)
        if st.get("sha256") and hashlib.sha256(raw).hexdigest() != st["sha256"]:
            fail("%s: CSV sha256 differs from pinned value" % name)
        if st.get("rows") and int(st["rows"]) != nrows:
            fail("%s: CSV rows %d != pinned %s" % (name, nrows, st["rows"]))
        if len(vals) < MIN_VALUES:
            if name in by_station:
                fail("%s: has %d values (< %d) but is in the index" % (name, len(vals), MIN_VALUES))
            continue
        r = by_station.get(name)
        if r is None:
            fail("%s: %d values but missing from index" % (name, len(vals)))
        exp = array.array("i", vals)
        if sys.byteorder != "little":
            exp.byteswap()
        blob = exp.tobytes()
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, name + ".bin")
        with open(os.path.join(droot, rel), "rb") as f:
            got = f.read()
        if got != blob:
            fail("%s: sample bytes differ from independent re-derivation" % name)
        lo, hi = min(vals), max(vals)
        distinct = len(set(vals))
        out16 = sum(1 for v in vals if v < -32768 or v > 32767)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "int",
                "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(blob), "value_count": len(vals), "min": lo, "max": hi,
                "values_outside_int16": out16, "sha256": hashlib.sha256(blob).hexdigest(),
                "source_csv_sha256": hashlib.sha256(raw).hexdigest()}
        for k, v in want.items():
            if r.get(k) != v:
                fail("%s: index field %s=%r expected %r" % (name, k, r.get(k), v))
        if distinct < MIN_DISTINCT or hi - lo < MIN_RANGE:
            fail("%s: degenerate (distinct=%d range=%d)" % (name, distinct, hi - lo))
        kept.append(name)
        tot_vals += len(vals)
        tot_bytes += len(blob)
        width_rows.append((name, len(vals), lo, hi, out16))

    if sorted(n + ".bin" for n in kept) != on_disk:
        fail("sample directory contents differ from expected kept stations")
    if len(kept) != len(index):
        fail("index has %d rows, expected %d" % (len(index), len(kept)))
    if ser["sample_count"] != len(kept) or ser["total_size_bytes"] != tot_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d != realized %d/%d" % (
            ser["sample_count"], ser["total_size_bytes"], len(kept), tot_bytes))
    sizes = sorted(w[1] for w in width_rows)
    med = sizes[len(sizes) // 2]
    if tot_vals < 10000 or med < 1000:
        fail("below floor: values=%d median=%d" % (tot_vals, med))

    print("width report (station values min max values_outside_int16):")
    for w in width_rows:
        print("  %s %d %d %d %d" % w)
    n16 = sum(1 for w in width_rows if w[4] > 0)
    v16 = sum(w[4] for w in width_rows)
    glo = min(w[2] for w in width_rows)
    ghi = max(w[3] for w in width_rows)
    print("width summary: samples=%d samples_leaving_int16=%d (%.1f%%) values_outside_int16=%d/%d (%.2f%%) "
          "global_min=%d global_max=%d" % (len(width_rows), n16, 100.0 * n16 / len(width_rows), v16, tot_vals,
                                           100.0 * v16 / tot_vals, glo, ghi))
    print("verify ok: stations_pinned=%d kept=%d values=%d bytes=%d median_values=%d" % (
        len(stations), len(kept), tot_vals, tot_bytes, med))


if __name__ == "__main__":
    main()
