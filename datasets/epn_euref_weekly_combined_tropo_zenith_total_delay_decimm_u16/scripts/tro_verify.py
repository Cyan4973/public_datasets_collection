#!/usr/bin/env python3
"""Independent verifier for epn_euref_weekly_combined_tropo_zenith_total_delay_decimm_u16.

Does not import tro_build.py. Re-derives every sample from the local source
files with a separately written parser (string slicing / str.partition, no
shared regexes), byte-compares, and checks the index, manifest totals, the
missing-value policy (no fill, no interpolation: values == data rows) and
non-degeneracy.
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "epn_euref_weekly_combined_tropo_zenith_total_delay_decimm_u16"
SERIES_ID = "trotot_zenith_total_delay_decimm_u16"
LO, HI = 10000, 30000


def fail(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def derive(path, week):
    with gzip.open(path, "rb") as fh:
        text = fh.read().decode("ascii")
    lines = text.splitlines()
    if "%=TRO 2.00" not in lines[0][:12]:
        fail(f"{path}: not TRO 2.00")
    names = units = None
    for ln in lines:
        t = ln.strip()
        if t[:22] == "TROPO PARAMETERS NAMES":
            names = t[22:].split()
        if t[:22] == "TROPO PARAMETERS UNITS":
            units = t[22:].split()
    if names is None or names[0] != "TROTOT" or units is None or units[0] != "1.0e+3":
        fail(f"{path}: TROTOT not first parameter with unit 1.0e+3 ({names}, {units})")
    stripped = [ln.strip() for ln in lines]
    a = [i for i, t in enumerate(stripped) if t.startswith("+TROP/SOLUTION")]
    b = [i for i, t in enumerate(stripped) if t.startswith("-TROP/SOLUTION")]
    if len(a) != 1 or len(b) != 1:
        fail(f"{path}: TROP/SOLUTION block count")
    sunday = dt.date(1980, 1, 6) + dt.timedelta(days=7 * week)
    vals = []
    keys = set()
    stations_order = []
    for t in stripped[a[0] + 1:b[0]]:
        if t[:1] == "*":
            continue
        parts = t.split()
        if len(parts) != len(names) + 2:
            fail(f"{path}: field count {t!r}")
        sta, ep, tro = parts[0], parts[1], parts[2]
        if len(sta) != 9:
            fail(f"{path}: station {sta!r}")
        yy, ddd, sss = ep.split(":")
        if len(yy) != 4 or len(ddd) != 3 or len(sss) != 5:
            fail(f"{path}: epoch {ep!r}")
        day = (dt.date(int(yy), 1, 1) + dt.timedelta(days=int(ddd) - 1) - sunday).days
        if day < 0 or day > 6 or int(sss) % 3600 != 1800:
            fail(f"{path}: epoch {ep} off week/lattice")
        if (sta, ep) in keys:
            fail(f"{path}: duplicate {sta} {ep}")
        keys.add((sta, ep))
        if not stations_order or stations_order[-1] != sta:
            if sta in stations_order:
                fail(f"{path}: station {sta} not contiguous")
            stations_order.append(sta)
        ip, dot, fp = tro.partition(".")
        if dot != "." or len(fp) != 1 or not ip.isdigit() or not fp.isdigit() or not ip.isascii():
            fail(f"{path}: TROTOT token {tro!r}")
        v = int(ip + fp)
        if v < LO or v > HI:
            fail(f"{path}: TROTOT {tro} out of range")
        vals.append(v)
    return vals, len(stations_order)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = args.data_dir if os.path.isabs(args.data_dir) else os.path.join(args.repo_root, args.data_dir)

    sources = []
    with open(os.path.join(args.recipe_dir, "sources.tsv"), encoding="ascii") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for ln in fh:
            if ln.strip():
                sources.append(dict(zip(hdr, ln.rstrip("\n").split("\t"))))
    by_week = {int(r["gps_week"]): r for r in sources}
    if len(by_week) != len(sources):
        fail("duplicate weeks in sources.tsv")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="ascii") as fh:
        rows = [json.loads(ln) for ln in fh if ln.strip()]
    if len(rows) != len(sources):
        fail(f"index rows {len(rows)} != sources {len(sources)}")

    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    total_bytes = 0
    total_vals = 0
    weeks_seen = set()
    global_distinct = set()
    sizes = []
    for r in rows:
        for k in required:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 16, "little", 2):
            fail(f"index row typing wrong: {r}")
        w = int(r["gps_week"])
        if w in weeks_seen or w not in by_week:
            fail(f"week {w} duplicated or not in sources.tsv")
        weeks_seen.add(w)
        exp_path = f"samples/{DATASET_ID}/{SERIES_ID}/gpsweek_{w:04d}.bin"
        if r["sample_path"] != exp_path:
            fail(f"sample_path {r['sample_path']} != {exp_path}")
        src = os.path.join(root, "downloads", DATASET_ID, "tro", by_week[w]["filename"])
        if os.path.getsize(src) != int(by_week[w]["size_bytes"]):
            fail(f"{src}: size differs from pin")
        vals, nsta = derive(src, w)
        expect = struct.pack(f"<{len(vals)}H", *vals)
        with open(os.path.join(root, exp_path), "rb") as fh:
            got = fh.read()
        if got != expect:
            fail(f"week {w}: sample bytes differ from independent re-derivation")
        if r["sample_size_bytes"] != len(got) or r["value_count"] != len(vals):
            fail(f"week {w}: index size/count mismatch")
        if r.get("min") != min(vals) or r.get("max") != max(vals) or r.get("station_count") != nsta:
            fail(f"week {w}: index min/max/station_count mismatch")
        if r.get("sha256") != hashlib.sha256(got).hexdigest():
            fail(f"week {w}: sha256 mismatch")
        distinct = set(vals)
        if len(vals) < 1000 or len(distinct) < 200 or max(vals) - min(vals) < 2000 or nsta < 50:
            fail(f"week {w}: degenerate sample (n={len(vals)}, distinct={len(distinct)}, stations={nsta})")
        global_distinct |= distinct
        total_bytes += len(got)
        total_vals += len(vals)
        sizes.append(len(vals))

    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {f for f in os.listdir(sdir) if f.endswith(".bin")}
    if on_disk != {os.path.basename(r["sample_path"]) for r in rows}:
        fail("sample directory contains files not in the index (or vice versa)")

    with open(os.path.join(args.recipe_dir, "manifest.toml"), "rb") as fh:
        man = tomllib.load(fh)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total_vals < 10000 or median < 1000:
        fail("below acceptance floor")
    print(f"verify ok samples={len(rows)} values={total_vals} bytes={total_bytes} median_values={median} "
          f"distinct_codes={len(global_distinct)}")


if __name__ == "__main__":
    main()
