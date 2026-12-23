#!/usr/bin/env python3
"""Independent verifier for hf_kirkhaskell_reskin_mlx90393_bz_field_codes_i16.

Re-derives every sample from the local samples.csv files with a separate
decoder (byte-level line split, exact integer arithmetic on the 4-decimal mT
text instead of float rounding, struct packing) and checks it byte for byte
against the build output, the index and the manifest. It applies the same
missing-value policy as the build (any empty/non-numeric/off-lattice Z cell,
short or long row, or sat outside 0/1 rejects the whole run) and requires the
same accept/reject decision for every included run. No network.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "hf_kirkhaskell_reskin_mlx90393_bz_field_codes_i16"
SERIES_ID = "run_mlx90393_bz_codes_i16"
SENSORS = ("ctr", "rgt", "lft", "far", "near")
NUM = re.compile(rb"^(-?)([0-9]+)(?:\.([0-9]{1,4}))?$")
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg):
    print(f"VERIFY FAIL: {msg}")
    sys.exit(1)


def to_tenthousandths(tok):
    m = NUM.match(tok)
    if not m:
        return None
    frac = (m.group(3) or b"").ljust(4, b"0")
    val = int(m.group(2)) * 10000 + int(frac)
    return -val if m.group(1) else val


def code_of(u):
    """u = value in 1e-4 mT. code*24.2 must be within 0.6 of u, i.e. |10u - 242c| <= 6."""
    c = (10 * u + 121) // 242
    if abs(10 * u - 242 * c) > 6:
        return None
    return c


def rederive(path):
    with open(path, "rb") as f:
        raw = f.read()
    if not raw.endswith(b"\n"):
        return None, "no final newline"
    lines = raw.split(b"\n")
    lines.pop()  # empty after the final newline
    header = lines[0].rstrip(b"\r").split(b",")
    try:
        zi = [header.index(f"Z_{s}_mT".encode()) for s in SENSORS]
        si = header.index(b"sat")
    except ValueError:
        return None, "header lacks a Z column or sat"
    ncol = len(header)
    cols = [[] for _ in SENSORS]
    sat_rows = 0
    for ln, line in enumerate(lines[1:], 1):
        parts = line.rstrip(b"\r").split(b",")
        if len(parts) != ncol:
            return None, f"row {ln} has {len(parts)} fields (header {ncol})"
        for k, j in enumerate(zi):
            u = to_tenthousandths(parts[j])
            if u is None:
                return None, f"row {ln} Z_{SENSORS[k]} cell {parts[j]!r} empty or non-numeric"
            c = code_of(u)
            if c is None:
                return None, f"row {ln} Z_{SENSORS[k]} {parts[j]!r} off lattice"
            if not -32768 <= c <= 32767:
                return None, f"row {ln} code outside int16"
            cols[k].append(c)
        if parts[si] not in (b"0", b"1"):
            return None, f"row {ln} sat {parts[si]!r}"
        sat_rows += parts[si] == b"1"
    n = len(cols[0])
    if n < 1000:
        return None, f"only {n} rows"
    for s, col in zip(SENSORS, cols):
        med = sorted(abs(x) for x in col)[n // 2]
        if med < 1000:
            return None, f"sensor {s} median |code| {med} < 1000"
        if len(set(col)) < 2:
            return None, f"sensor {s} constant"
    return (cols, n, sat_rows), None


def read_manifest_series(path):
    """Minimal parse of the [[series]] block fields we check (stdlib tomllib if present)."""
    try:
        import tomllib
        with open(path, "rb") as f:
            m = tomllib.load(f)
        return m
    except ImportError:
        fail("tomllib unavailable (python >= 3.11 required)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--runs", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()

    runs = []
    for line in open(a.runs, encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        p = line.rstrip("\n").split("\t")
        runs.append((p[0], p[1], p[3], int(p[4]), p[5], p[6]))
    if len(runs) != 60:
        fail(f"runs.tsv has {len(runs)} runs, expected 60")

    index = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    by_run = {}
    for r in index:
        for k in REQUIRED_INDEX:
            if k not in r:
                fail(f"index row lacks {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            fail(f"index row has wrong typing: {r['sample_path']}")
        if r["run_id"] in by_run:
            fail(f"duplicate index run {r['run_id']}")
        by_run[r["run_id"]] = r
    stats = json.load(open(a.stats, encoding="utf-8"))
    rejected_build = {x["run_id"] for x in stats["runs_rejected"]}

    shas = set()
    total_bytes = total_vals = total_sat = 0
    for rid, skin, status, csv_bytes, hkind, hval in runs:
        if status != "included":
            if rid in by_run:
                fail(f"policy-excluded run {rid} ({status}) appears in the index")
            continue
        path = os.path.join(a.download_dir, "collect", rid, "samples.csv")
        if os.path.getsize(path) != csv_bytes:
            fail(f"{path} size differs from runs.tsv")
        res, why = rederive(path)
        if res is None:
            if rid in by_run or rid not in rejected_build:
                fail(f"run {rid}: verifier rejects ({why}) but build kept it")
            print(f"run={rid} rejected by both build and verify: {why}")
            continue
        if rid not in by_run:
            fail(f"run {rid}: verifier accepts but build did not emit it")
        cols, n, sat_rows = res
        flat = [v for col in cols for v in col]
        expect = struct.pack(f"<{len(flat)}h", *flat)
        r = by_run[rid]
        spath = os.path.join(a.data_root, r["sample_path"])
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{rid}.bin":
            fail(f"unexpected sample_path {r['sample_path']}")
        with open(spath, "rb") as f:
            got = f.read()
        if got != expect:
            fail(f"run {rid}: sample bytes differ from independent re-derivation")
        if (r["sample_size_bytes"], r["value_count"], r["rows"]) != (len(got), len(flat), n):
            fail(f"run {rid}: index sizes wrong")
        if r["sensor_value_offsets"] != [k * n for k in range(6)] or r["sensor_order"] != list(SENSORS):
            fail(f"run {rid}: sensor boundaries wrong")
        if (r["min"], r["max"]) != (min(flat), max(flat)) or r["sat_rows"] != sat_rows:
            fail(f"run {rid}: index min/max/sat_rows wrong")
        for s, col in zip(SENSORS, cols):
            if r["per_sensor_min_max"][s] != {"min": min(col), "max": max(col)}:
                fail(f"run {rid}: per-sensor min/max wrong for {s}")
        sha = hashlib.sha256(got).hexdigest()
        if sha != r["sha256"] or sha in shas:
            fail(f"run {rid}: sha256 mismatch or duplicate payload")
        shas.add(sha)
        total_bytes += len(got)
        total_vals += len(flat)
        total_sat += sat_rows
        print(f"ok run={rid} skin={skin} rows={n} values={len(flat)} sat_rows={sat_rows} "
              f"range=[{min(flat)},{max(flat)}] distinct={len(set(flat))}")

    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(out_dir) if f.endswith(".bin"))
    if on_disk != sorted(f"{rid}.bin" for rid in by_run):
        fail("sample directory contents differ from the index")

    m = read_manifest_series(a.manifest)
    series = [s for s in m["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest lacks the primary series")
    s = series[0]
    if s.get("role") != "primary" or s.get("numeric_kind") != "int" or s.get("bit_width") != 16:
        fail("manifest series typing wrong")
    if s["sample_count"] != len(by_run) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(by_run)}/{total_bytes}")
    vc = sorted(r["value_count"] for r in index)
    median = vc[len(vc) // 2]
    if total_vals < 10000 or median < 1000:
        fail("acceptance floor not met")
    print(f"VERIFY OK samples={len(by_run)} bytes={total_bytes} values={total_vals} "
          f"median_values={median} sat_rows={total_sat}")


if __name__ == "__main__":
    main()
