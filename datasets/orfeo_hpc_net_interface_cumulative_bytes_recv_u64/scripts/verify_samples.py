#!/usr/bin/env python3
"""Independent verification of the ORFEO bytes_recv samples.

Re-decodes every pinned day file (shared Parquet reader orfeopq.py, which
verify.sh self-tests first), regroups rows with separately written code,
re-applies the selection rules, and compares every sample byte, every index
field, the ingest statistics and the manifest counts. Rejects constant,
near-duplicate and sub-floor output.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orfeopq as P  # noqa: E402

DATASET_ID = "orfeo_hpc_net_interface_cumulative_bytes_recv_u64"
SERIES_ID = "interface_bytes_recv_u64"
IFACE_RE = re.compile(r"^(bond[0-9]+|ib[a-z0-9]+|eth[0-9]+|en[a-z0-9]+)$")
MIN_ROWS = 1000
MIN_CHANGED = 0.10
REQUIRED = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg):
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def load_resources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    if lines[0] != "day\tfile\tsize_bytes\tsha256":
        fail("resources.tsv header")
    return [dict(zip(("day", "file", "size", "sha256"), ln.split("\t"))) for ln in lines[1:] if ln]


def rederive_day(path, day):
    """Return {key_bytes: (array ts, array value)} in file row order for one day file."""
    lo = int(dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp()) * 10**6
    hi = lo + 86_400 * 10**6
    groups = {}
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        names = [el[4].decode() for el in meta[2][1:]]
        if names != ["timestamp", "host", "interface", "bytes_sent", "bytes_recv", "packets_sent", "packets_recv"]:
            fail(f"{day}: schema {names}")
        leaves = P.schema_leaves(meta)
        total = 0
        for nrows, cols in P.column_chunks(meta, ["timestamp", "host", "interface", "bytes_recv"]):
            got = {}
            for name in ("timestamp", "host", "interface", "bytes_recv"):
                defs, vals = P.decode_chunk(P.read_chunk(fh, cols[name]), cols[name], leaves[name][1])
                if sum(defs) != nrows:
                    fail(f"{day}: column {name} has nulls (policy: fatal)")
                got[name] = vals
            for t, h, f, v in zip(got["timestamp"], got["host"], got["interface"], got["bytes_recv"]):
                if not lo <= t < hi:
                    fail(f"{day}: timestamp {t} outside the UTC day")
                if v < 0:
                    fail(f"{day}: negative bytes_recv")
                g = groups.get(h + b"\x00" + f)
                if g is None:
                    g = groups[h + b"\x00" + f] = (array("q"), array("q"))
                g[0].append(t)
                g[1].append(v)
            total += nrows
        if total != meta[3]:
            fail(f"{day}: row total {total} != {meta[3]}")
    return groups, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resources", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = args.data_root
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    stats_path = os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")
    rows = [json.loads(ln) for ln in open(index_path, encoding="utf-8") if ln.strip()]
    stats = json.load(open(stats_path, encoding="utf-8"))
    by_path = {}
    for r in rows:
        if not REQUIRED <= set(r):
            fail(f"index row missing fields: {sorted(REQUIRED - set(r))}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 64, "little", 8):
            fail(f"index row typing wrong: {r['sample_path']}")
        if r["sample_size_bytes"] != 8 * r["value_count"]:
            fail(f"size/count mismatch {r['sample_path']}")
        if r["sample_path"] in by_path:
            fail(f"duplicate sample_path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    expected_paths = set()
    for res in load_resources(args.resources):
        day = res["day"]
        path = os.path.join(args.downloads, res["file"])
        if os.path.getsize(path) != int(res["size"]):
            fail(f"{path} size")
        groups, total = rederive_day(path, day)
        dstat = stats["days"].get(day)
        if not dstat or dstat["rows"] != total or dstat["keys"] != len(groups):
            fail(f"{day}: ingest stats disagree (rows {total}, keys {len(groups)})")
        n_excluded = 0
        for key in sorted(groups):
            host, iface = (x.decode("ascii") for x in key.split(b"\x00"))
            gts, gvals = groups[key]
            order = sorted(range(len(gts)), key=gts.__getitem__)  # stable: file order on ties
            ts = [gts[j] for j in order]
            vals = [gvals[j] for j in order]
            n = len(vals)
            changed = sum(a != b for a, b in zip(vals, vals[1:]))
            keep = bool(IFACE_RE.match(iface)) and n >= MIN_ROWS and changed >= MIN_CHANGED * (n - 1)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{day}/{host}__{iface}.bin"
            if not keep:
                n_excluded += 1
                if rel in by_path:
                    fail(f"{rel} emitted but fails the selection rules")
                continue
            expected_paths.add(rel)
            r = by_path.get(rel)
            if r is None:
                fail(f"{rel} missing from index")
            payload = struct.pack(f"<{n}Q", *vals)
            with open(os.path.join(root, rel), "rb") as fh:
                disk = fh.read()
            if disk != payload:
                fail(f"{rel}: sample bytes differ from re-derivation")
            if hashlib.sha256(disk).hexdigest() != r.get("sha256"):
                fail(f"{rel}: sha256 mismatch")
            checks = {
                "value_count": n, "day": day, "host": host, "interface": iface,
                "first_timestamp_us": ts[0], "last_timestamp_us": ts[-1],
                "min": min(vals), "max": max(vals),
                "counter_decreases": sum(b < a for a, b in zip(vals, vals[1:])),
                "duplicate_timestamps": sum(b == a for a, b in zip(ts, ts[1:])),
                "gaps_over_1p5s": sum(b - a > 1_500_000 for a, b in zip(ts, ts[1:])),
            }
            for k, v in checks.items():
                if r.get(k) != v:
                    fail(f"{rel}: index {k}={r.get(k)} expected {v}")
            if len(set(vals)) < 2:
                fail(f"{rel}: constant series")
        if n_excluded != sum(len(v) for v in dstat["excluded"].values()):
            fail(f"{day}: excluded count {n_excluded} disagrees with ingest stats")
        print(f"verified day={day} rows={total} keys={len(groups)} kept={len(groups) - n_excluded} "
              f"excluded={n_excluded}", flush=True)

    if set(by_path) != expected_paths:
        fail(f"index has {len(set(by_path) - expected_paths)} unexpected rows")
    on_disk = set()
    sdir = os.path.join(root, "samples", DATASET_ID)
    for dp, _dn, files in os.walk(sdir):
        for f in files:
            on_disk.add(os.path.relpath(os.path.join(dp, f), root))
    if on_disk != expected_paths:
        fail(f"sample directory has {len(on_disk - expected_paths)} stray and "
             f"{len(expected_paths - on_disk)} missing files")
    if len({r["sha256"] for r in rows}) != len(rows):
        fail("duplicate sample payloads")

    counts = sorted(r["value_count"] for r in rows)
    total_values = sum(counts)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    median = counts[len(counts) // 2]
    if total_values < 10_000 or median < 1_000:
        fail(f"below floor: values={total_values} median={median}")
    manifest = tomllib.loads(open(args.manifest, encoding="utf-8").read())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series entry")
    s = series[0]
    if (s["sample_count"], s["total_size_bytes"]) != (len(rows), total_bytes):
        fail(f"manifest counts {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median}")


if __name__ == "__main__":
    main()
