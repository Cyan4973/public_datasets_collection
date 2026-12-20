#!/usr/bin/env python3
"""Preflight, build and verify for hf_olmo_power_telemetry_phase_start_mono_ns_i64.

Subcommands
  preflight --file F --run R --pins P   footer/schema/row-count/statistics check
  build     --data-root D --pins P      decode, group per (node, rank), write samples + index
  verify    --data-root D --pins P --manifest M
                                        independent re-derivation and checks

Natural record: the complete phase timeline of one GPU rank in one training run
= all rows of runs/<run>/phases.parquet with one (node, rank), in file order.
The emitted value is start_mono_ns (int64, host CLOCK_MONOTONIC ns) unchanged.
"""

import argparse
import hashlib
import json
import os
import sys
import tomllib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import olmopq as P  # noqa: E402

DATASET_ID = "hf_olmo_power_telemetry_phase_start_mono_ns_i64"
SERIES_ID = "start_mono_ns_i64"
CREATED_BY = "parquet-cpp-arrow version 26.0.1"
EXPECTED_COLUMNS = [
    "run", "node", "rack_id", "rank", "step", "category", "phase", "clock_domain",
    "start_mono_ns", "end_mono_ns", "start_wall_ns", "end_wall_ns", "start_rel_s",
    "dur_ms", "microbatch", "pp_stage", "part", "label",
]
READ_COLUMNS = ["run", "node", "rank", "start_mono_ns"]
MIN_NS = 10**13          # > ~2.8 h of uptime; real minimum is 1.97e14
MAX_NS = 1 << 62         # far above any plausible uptime (real max 3.80e15)
MIN_SAMPLE_VALUES = 500  # per rank timeline (real minimum is ~1,000)
MIN_SPAN_NS = 10**10     # a rank timeline covers >= 10 s of training
MIN_DISTINCT_FRAC = 0.95  # tied starts are real but rare (< 1 %)
MIN_MEDIAN_VALUES = 1000


def fail(msg):
    raise SystemExit(f"FATAL: {msg}")


def read_pins(path, keep_only=True):
    rows = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rec = dict(zip(header, line.rstrip("\n").split("\t")))
            for k in ("size_bytes", "num_rows", "row_groups", "start_null_count", "start_min", "start_max"):
                rec[k] = int(rec[k])
            if keep_only and rec["decision"] != "keep":
                continue
            rows.append(rec)
    return rows


def parquet_path(data_root, run):
    return os.path.join(data_root, "downloads", DATASET_ID, "runs", run, "phases.parquet")


def check_footer(meta, pin):
    """Structural contract shared by preflight, build and verify."""
    run = pin["run"]
    created = meta.get(6, b"").decode()
    if created != CREATED_BY:
        fail(f"{run}: created_by {created!r} != {CREATED_BY!r}")
    leaves = P.schema_leaves(meta)
    if list(leaves) != EXPECTED_COLUMNS:
        fail(f"{run}: schema columns {list(leaves)} != expected")
    for c in ("rank", "start_mono_ns"):
        if leaves[c][0] != P.INT64:
            fail(f"{run}: {c} physical type {leaves[c][0]} is not INT64")
    for c in ("run", "node"):
        if leaves[c][0] != P.BYTE_ARRAY:
            fail(f"{run}: {c} physical type {leaves[c][0]} is not BYTE_ARRAY")
    if meta[3] != pin["num_rows"]:
        fail(f"{run}: num_rows {meta[3]} != pinned {pin['num_rows']}")
    rgs = P.column_chunks(meta, READ_COLUMNS)
    if len(rgs) != pin["row_groups"]:
        fail(f"{run}: {len(rgs)} row groups != pinned {pin['row_groups']}")
    if sum(r[0] for r in rgs) != pin["num_rows"]:
        fail(f"{run}: row groups do not sum to num_rows")
    smin, smax = None, None
    for nrows, cols in rgs:
        for c in READ_COLUMNS:
            info = cols[c]
            if info["num_values"] != nrows:
                fail(f"{run}: column {c} num_values {info['num_values']} != rows {nrows}")
            if info["null_count"] not in (0, None):
                fail(f"{run}: column {c} has {info['null_count']} nulls")
            if info["codec"] not in (0, 6):
                fail(f"{run}: column {c} codec {info['codec']} not UNCOMPRESSED/ZSTD")
        st = cols["start_mono_ns"]
        if st["null_count"] != 0:
            fail(f"{run}: start_mono_ns null_count statistic missing or nonzero")
        lo = int.from_bytes(st["min_value"], "little", signed=True)
        hi = int.from_bytes(st["max_value"], "little", signed=True)
        smin = lo if smin is None else min(smin, lo)
        smax = hi if smax is None else max(smax, hi)
    if (smin, smax) != (pin["start_min"], pin["start_max"]):
        fail(f"{run}: start_mono_ns footer stats {smin}..{smax} != pinned")
    return leaves, rgs


def decode_run(path, pin):
    """Return (run_values, node_values, rank array, start array) over all row groups."""
    out = {"run": [], "node": [], "rank": array("q"), "start_mono_ns": array("q")}
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        leaves, rgs = check_footer(meta, pin)
        for nrows, cols in rgs:
            for c in READ_COLUMNS:
                max_def = 1 if leaves[c][1] == 1 else 0
                defs, vals = P.decode_chunk(P.read_chunk(fh, cols[c]), cols[c], max_def)
                if len(vals) != nrows or (max_def and defs.count(1) != nrows):
                    fail(f"{pin['run']}: column {c} has nulls in a row group of {nrows} rows")
                out[c].extend(vals)
    n = pin["num_rows"]
    if any(len(out[c]) != n for c in READ_COLUMNS):
        fail(f"{pin['run']}: decoded column lengths differ from num_rows")
    run_b = pin["run"].encode()
    if any(v != run_b for v in set(out["run"])):
        fail(f"{pin['run']}: run column holds {sorted(set(out['run']))[:3]}")
    s = out["start_mono_ns"]
    if min(s) != pin["start_min"] or max(s) != pin["start_max"]:
        fail(f"{pin['run']}: decoded start_mono_ns range differs from footer statistics")
    return out


def short_host(node):
    h = node.decode()
    if not h or "/" in h or ".." in h or not all(ch.isalnum() or ch in "-._" for ch in h):
        fail(f"unsafe node name {h!r}")
    return h.split(".")[0]


def group_ranks(cols, run):
    """Group rows by (node, rank) in first-appearance order, keeping file order.

    Returns a list of dicts with the start values (stably sorted if the file
    order is not chronological within the rank) and bookkeeping."""
    groups = {}
    order = []
    last_key = None
    switches = 0
    for node, rank, start in zip(cols["node"], cols["rank"], cols["start_mono_ns"]):
        key = (node, rank)
        if key != last_key:
            switches += 1
            last_key = key
        g = groups.get(key)
        if g is None:
            g = groups[key] = array("q")
            order.append(key)
        g.append(start)
    contiguous = switches == len(order)
    out = []
    hosts = {}
    for node, rank in order:
        host = short_host(node)
        if hosts.setdefault(host, node) != node:
            fail(f"{run}: two node names share the short host {host}")
        vals = groups[(node, rank)]
        inversions = sum(1 for a, b in zip(vals, vals[1:]) if b < a)
        if inversions:
            vals = array("q", sorted(vals))  # Python's sort is stable
        out.append({
            "node": node.decode(), "host": host, "rank": rank, "values": vals,
            "file_order_inversions": inversions,
        })
    return out, contiguous


def sample_checks(name, vals):
    n = len(vals)
    if n < MIN_SAMPLE_VALUES:
        fail(f"{name}: only {n} values")
    lo, hi = vals[0], vals[-1]
    if lo < MIN_NS or hi >= MAX_NS:
        fail(f"{name}: values {lo}..{hi} outside the CLOCK_MONOTONIC plausibility window")
    if any(b < a for a, b in zip(vals, vals[1:])):
        fail(f"{name}: timeline not non-decreasing")
    if hi - lo < MIN_SPAN_NS:
        fail(f"{name}: timeline spans only {hi - lo} ns")
    distinct = len(set(vals))
    if distinct < MIN_DISTINCT_FRAC * n:
        fail(f"{name}: only {distinct} distinct values of {n}")
    return distinct


def sample_name(run, host, rank):
    return f"{run}__{host}__rank{rank:02d}.bin"


def index_row(rel_path, vals, run, node, rank, inversions, distinct, digest):
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel_path,
        "numeric_kind": "int",
        "bit_width": 64,
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": 8 * len(vals),
        "value_count": len(vals),
        "run": run,
        "node": node,
        "rank": rank,
        "min": vals[0],
        "max": vals[-1],
        "distinct_values": distinct,
        "file_order_inversions": inversions,
        "sha256": digest,
    }


def to_le_bytes(vals):
    a = array("q", vals)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


# ----------------------------------------------------------------- commands --


def cmd_preflight(args):
    pins = {p["run"]: p for p in read_pins(args.pins)}
    pin = pins.get(args.run) or fail(f"run {args.run} not pinned as keep")
    with open(args.file, "rb") as fh:
        meta = P.read_file_footer(fh)
    check_footer(meta, pin)
    print(f"preflight_ok run={args.run} rows={pin['num_rows']} start={pin['start_min']}..{pin['start_max']}")


def cmd_build(args):
    root = args.data_root
    pins = read_pins(args.pins)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(idir, exist_ok=True)
    for f in os.listdir(sdir):
        if f.endswith(".bin") or f.endswith(".tmp"):
            os.remove(os.path.join(sdir, f))
    rows = []
    total_inv = 0
    noncontig = []
    for pin in pins:
        cols = decode_run(parquet_path(root, pin["run"]), pin)
        groups, contiguous = group_ranks(cols, pin["run"])
        if not contiguous:
            noncontig.append(pin["run"])
        run_inv = 0
        run_vals = 0
        for g in groups:
            vals = g["values"]
            name = sample_name(pin["run"], g["host"], g["rank"])
            distinct = sample_checks(name, vals)
            data = to_le_bytes(vals)
            tmp = os.path.join(sdir, name + ".tmp")
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, os.path.join(sdir, name))
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
            rows.append(index_row(rel, vals, pin["run"], g["node"], g["rank"], g["file_order_inversions"],
                                  distinct, hashlib.sha256(data).hexdigest()))
            run_inv += g["file_order_inversions"]
            run_vals += len(vals)
        if run_vals != pin["num_rows"]:
            fail(f"{pin['run']}: emitted {run_vals} values != {pin['num_rows']} rows")
        total_inv += run_inv
        print(f"run_ok {pin['run']} ranks={len(groups)} values={run_vals} contiguous={contiguous} "
              f"file_order_inversions={run_inv}", flush=True)
    rows.sort(key=lambda r: r["sample_path"])
    counts = sorted(r["value_count"] for r in rows)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if median < MIN_MEDIAN_VALUES:
        fail(f"median sample size {median} < {MIN_MEDIAN_VALUES}")
    tmp = os.path.join(idir, "samples.jsonl.tmp")
    with open(tmp, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idir, "samples.jsonl"))
    total_vals = sum(counts)
    print(f"build_ok runs={len(pins)} samples={len(rows)} values={total_vals} bytes={8 * total_vals} "
          f"median_values={median} min_values={counts[0]} max_values={counts[-1]} "
          f"stable_sorted_inversions={total_inv} noncontiguous_runs={noncontig}")


def cmd_verify(args):
    """Independent re-derivation: rows are re-read and partitioned by a
    different algorithm (row indices per (node, rank), then a stable sort of the
    indices by start value), every sample is byte-compared, every index field
    recomputed, and manifest counts checked."""
    root = args.data_root
    pins = read_pins(args.pins)
    manifest = tomllib.load(open(args.manifest, "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        fail("manifest must declare exactly one primary series start_mono_ns_i64")
    series = series[0]
    if (series["numeric_kind"], series["bit_width"], series["endianness"]) != ("int", 64, "little"):
        fail("manifest numeric type mismatch")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = {}
    with open(index_path) as fh:
        for line in fh:
            r = json.loads(line)
            if r["sample_path"] in index:
                fail(f"duplicate index row {r['sample_path']}")
            index[r["sample_path"]] = r
    expected = {}
    for pin in pins:
        cols = decode_run(parquet_path(root, pin["run"]), pin)
        idx_by_key = {}
        first_seen = []
        for i, (node, rank) in enumerate(zip(cols["node"], cols["rank"])):
            lst = idx_by_key.get((node, rank))
            if lst is None:
                lst = idx_by_key[(node, rank)] = []
                first_seen.append((node, rank))
            lst.append(i)
        start = cols["start_mono_ns"]
        covered = 0
        for node, rank in first_seen:
            ids = idx_by_key[(node, rank)]
            inv = sum(1 for a, b in zip(ids, ids[1:]) if start[b] < start[a])
            ids_sorted = sorted(ids, key=lambda i: start[i])  # stable: ties keep file order
            vals = array("q", (start[i] for i in ids_sorted))
            name = sample_name(pin["run"], node.decode().split(".")[0], rank)
            distinct = sample_checks(name, vals)
            data = to_le_bytes(vals)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
            if rel in expected:
                fail(f"two rank timelines map to {rel}")
            expected[rel] = index_row(rel, vals, pin["run"], node.decode(), rank, inv, distinct,
                                      hashlib.sha256(data).hexdigest())
            covered += len(ids)
            on_disk = open(os.path.join(root, rel), "rb").read()
            if on_disk != data:
                fail(f"{rel}: bytes differ from the re-derived timeline")
        if covered != pin["num_rows"]:
            fail(f"{pin['run']}: partition covers {covered} of {pin['num_rows']} rows")
        print(f"verify_run_ok {pin['run']} ranks={len(first_seen)} values={covered}", flush=True)
    if set(index) != set(expected):
        fail(f"index/sample set mismatch: extra={sorted(set(index) - set(expected))[:3]} "
             f"missing={sorted(set(expected) - set(index))[:3]}")
    for rel, exp in expected.items():
        if index[rel] != exp:
            diff = {k: (index[rel].get(k), v) for k, v in exp.items() if index[rel].get(k) != v}
            fail(f"{rel}: index fields differ {diff}")
    on_disk = sorted(f for f in os.listdir(sdir))
    want = sorted(os.path.basename(r) for r in expected)
    if on_disk != want:
        fail(f"stray or missing sample files: {sorted(set(on_disk) ^ set(want))[:5]}")
    counts = sorted(r["value_count"] for r in expected.values())
    total_vals = sum(counts)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if median < MIN_MEDIAN_VALUES:
        fail(f"median sample size {median} < {MIN_MEDIAN_VALUES}")
    if total_vals < 10000:
        fail("below the 10,000-value floor")
    if len({r["sha256"] for r in expected.values()}) != len(expected):
        fail("duplicate sample payloads")
    if series["sample_count"] != len(expected):
        fail(f"manifest sample_count {series['sample_count']} != {len(expected)}")
    if series["total_size_bytes"] != 8 * total_vals:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != {8 * total_vals}")
    print(f"verify_ok samples={len(expected)} values={total_vals} bytes={8 * total_vals} median_values={median} "
          f"runs={len(pins)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preflight")
    p.add_argument("--file", required=True)
    p.add_argument("--run", required=True)
    p.add_argument("--pins", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    b.add_argument("--pins", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--data-root", required=True)
    v.add_argument("--pins", required=True)
    v.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"preflight": cmd_preflight, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
