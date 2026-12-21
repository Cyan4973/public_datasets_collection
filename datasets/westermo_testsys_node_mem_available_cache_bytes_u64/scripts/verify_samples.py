#!/usr/bin/env python3
"""Independent re-derivation of the Westermo memory gauge samples.

Written separately from westermo_mem.py: parses each CSV with the csv module
into column dicts, applies the same missing-value policy (drop rows with
server-up empty or <= 0, drop empty cells per series, everything else strict),
and compares every sample file byte-for-byte, every index row, the ingest
statistics and the manifest counts. Rejects constant/degenerate samples.
"""
import argparse
import csv
import hashlib
import json
import os
import sys
import tomllib
from array import array

DATASET_ID = "westermo_testsys_node_mem_available_cache_bytes_u64"
COLUMNS = {"mem_available_bytes_u64": "sys-mem-available", "mem_cache_bytes_u64": "sys-mem-cache"}
NEEDED = ["timestamp", "load-1m", "load-5m", "load-15m", "sys-mem-swap-total", "sys-mem-swap-free",
          "sys-mem-free", "sys-mem-cache", "sys-mem-buffered", "sys-mem-available", "sys-mem-total",
          "sys-fork-rate", "sys-interrupt-rate", "sys-context-switch-rate", "disk-io-time",
          "disk-bytes-read", "disk-bytes-written", "disk-io-read", "disk-io-write", "cpu-iowait",
          "cpu-system", "cpu-user", "server-up"]


def fail(msg):
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def as_uint(s, where):
    if not s or not s.isascii() or not s.isdigit():
        fail(f"non-integer {s!r} at {where}")
    return int(s)


def derive(path):
    with open(path, newline="", encoding="ascii") as fh:
        rd = csv.reader(fh)
        header = next(rd)
        hdr_ok = header == NEEDED or header == NEEDED[:14] + ["sys-thermal"] + NEEDED[14:]
        if not hdr_ok:
            fail(f"{path}: header {header}")
        pos = {name: j for j, name in enumerate(header)}
        out = {sid: array("Q") for sid in COLUMNS}
        empties = {sid: 0 for sid in COLUMNS}
        down = 0
        n = 0
        tss = []
        cur_tot = None
        first_tot = None
        changes = []
        last_kept_ts = None
        for row in rd:
            n += 1
            if len(row) != len(header):
                fail(f"{path}: row {n} has {len(row)} fields")
            tss.append(as_uint(row[pos["timestamp"]], f"{path} row {n} timestamp"))
            up = row[pos["server-up"]]
            if not up or not float(up) > 0:
                down += 1
                continue
            tot = as_uint(row[pos["sys-mem-total"]], f"{path} row {n} total")
            if tot & 4095:
                fail(f"{path} row {n} total {tot} off the page lattice")
            ts_now = tss[-1]
            if cur_tot is None:
                cur_tot = first_tot = tot
            elif tot != cur_tot:
                # allowed only after a timestamp gap (reboot) and by <= 1 MiB
                if ts_now - last_kept_ts <= 30 or abs(tot - cur_tot) > 1048576:
                    fail(f"{path} row {n}: sys-mem-total {cur_tot} -> {tot} not a small post-gap change")
                changes.append([ts_now, cur_tot, tot])
                cur_tot = tot
            last_kept_ts = ts_now
            for sid, col in COLUMNS.items():
                c = row[pos[col]]
                if c == "":
                    empties[sid] += 1
                    continue
                v = as_uint(c, f"{path} row {n} {col}")
                if v & 4095:
                    fail(f"{path} row {n} {col}={v} off the 4096 page lattice")
                if v > tot:
                    fail(f"{path} row {n} {col}={v} > total {tot}")
                out[sid].append(v)
    if cur_tot is None:
        fail(f"{path}: no kept rows")
    steps = [b - a for a, b in zip(tss, tss[1:])]
    if any(s < 0 for s in steps):
        fail(f"{path}: timestamps not monotonic")
    stats = {
        "rows_total": n,
        "rows_dropped_server_down": down,
        "duplicate_timestamps": steps.count(0),
        "gaps_multiple_of_30s": sum(1 for s in steps if s > 30 and s % 30 == 0),
        "irregular_steps": sum(1 for s in steps if s % 30 != 0),
        "mem_total_bytes": first_tot,
        "mem_total_changes": changes,
    }
    return out, empties, stats


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--resources", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--manifest", required=True)
    a = p.parse_args()
    root = a.data_root

    files = []
    with open(a.resources) as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if parts[0] and parts[0] != "system":
                files.append((int(parts[0]), parts[1]))
    if sorted(s for s, _ in files) != list(range(1, 20)):
        fail("resources.tsv does not list systems 1..19")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = {}
    with open(idx_path) as fh:
        for line in fh:
            r = json.loads(line)
            index[(r["series_id"], r["system"])] = r
    if len(index) != 19 * len(COLUMNS):
        fail(f"index has {len(index)} rows, expected {19 * len(COLUMNS)}")
    ingest = json.load(open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")))

    totals = {sid: [0, 0] for sid in COLUMNS}
    for system, fname in sorted(files):
        out, empties, stats = derive(os.path.join(a.downloads, fname))
        ing = ingest[fname]
        for k, v in stats.items():
            if ing[k] != v:
                fail(f"{fname}: ingest_stats {k}={ing[k]} but re-derived {v}")
        for sid, arr in out.items():
            if sys.byteorder != "little":
                arr.byteswap()
            blob = arr.tobytes()
            r = index[(sid, system)]
            rel = f"samples/{DATASET_ID}/{sid}/system-{system:02d}.bin"
            if r["sample_path"] != rel:
                fail(f"{sid} system {system}: sample_path {r['sample_path']}")
            with open(os.path.join(root, rel), "rb") as fh:
                disk = fh.read()
            if disk != blob:
                fail(f"{rel}: bytes differ from re-derivation ({len(disk)} vs {len(blob)})")
            vals = out[sid] if sys.byteorder == "little" else array("Q", blob)
            nd = len(set(vals))
            if len(vals) < 1000 or nd < 100 or min(vals) == max(vals):
                fail(f"{rel}: degenerate (n={len(vals)}, distinct={nd})")
            expect = {
                "dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "uint", "bit_width": 64,
                "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(blob),
                "value_count": len(vals), "min": min(vals), "max": max(vals), "distinct_values": nd,
                "empty_cells_dropped": empties[sid], "sha256": hashlib.sha256(blob).hexdigest(),
                "source_column": COLUMNS[sid],
                **stats,
            }
            for k, v in expect.items():
                if r.get(k) != v:
                    fail(f"{rel}: index {k}={r.get(k)!r}, expected {v!r}")
            totals[sid][0] += 1
            totals[sid][1] += len(blob)
        print(f"ok {fname}: " + ", ".join(f"{sid}={len(out[sid])}" for sid in COLUMNS))

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    seen = set()
    for s in man["series"]:
        sid = s["id"]
        if sid not in totals:
            continue
        seen.add(sid)
        if s["sample_count"] != totals[sid][0] or s["total_size_bytes"] != totals[sid][1]:
            fail(f"manifest {sid}: sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                 f"vs realized {totals[sid][0]}/{totals[sid][1]}")
    if seen != set(COLUMNS):
        fail(f"manifest series {sorted(seen)} != {sorted(COLUMNS)}")
    # no stray sample files
    for sid in COLUMNS:
        d = os.path.join(root, "samples", DATASET_ID, sid)
        bins = sorted(f for f in os.listdir(d) if f.endswith(".bin"))
        if len(bins) != 19:
            fail(f"{d}: {len(bins)} .bin files, expected 19")
    for sid, (n, b) in totals.items():
        print(f"series {sid}: samples={n} bytes={b}")
    print("verify ok")


if __name__ == "__main__":
    main()
