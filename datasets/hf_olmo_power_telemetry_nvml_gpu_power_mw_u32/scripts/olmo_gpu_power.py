#!/usr/bin/env python3
"""Decode, convert, split and verify the gpu_power_50hz.power_w traces.

Local inputs (written by download.sh) per kept run:
  downloads/<id>/runs/<run>/footer.bin            Parquet footer (FileMetaData + len + PAR1)
  downloads/<id>/runs/<run>/rg<k>.<column>.chunk  exact column-chunk bytes (dictionary page
                                                  included) of node, gpu and power_w

Commands:
  preflight --run R   decode-check one run's downloaded pieces (download.sh)
  build               write one LE uint32 milliwatt sample per (run, node, gpu) + index
  verify              independently re-derive every sample, byte-compare, recompute the
                      index, check selection, stray files and manifest counts
"""

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
from array import array
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import discover_pins as D  # noqa: E402
import olmopq as P  # noqa: E402

DATASET_ID = "hf_olmo_power_telemetry_nvml_gpu_power_mw_u32"
SERIES_ID = "gpu_power_mw_u32"
COLUMNS = ["node", "gpu", "power_w"]
SCHEMA = [("run", P.BYTE_ARRAY), ("node", P.BYTE_ARRAY), ("rack_id", P.BYTE_ARRAY), ("gpu", P.INT64),
          ("t_mono_ns", P.INT64), ("t_raw_mono_ns", P.INT64), ("t_wall_ns", P.INT64),
          ("t_rel_s", P.DOUBLE), ("power_w", P.DOUBLE)]
CREATED_BY = "parquet-cpp-arrow version 26.0.1"
GPUS_PER_NODE = 8
# Plausibility window for one B300 board (1,100 W cap; idle ~175-240 W; short
# transients above the cap are real). Values outside are fatal.
MIN_MW = 20_000
MAX_MW = 3_000_000
MIN_SAMPLE_VALUES = 10_000      # each trace is a 50 Hz recording of a whole job (> 3 min)
MIN_DISTINCT = 500
MIN_RANGE_MW = 100_000          # every real trace spans idle and load (> 100 W swing)
MIN_MEDIAN_VALUES = 1_000
EXPECTED_KEEP_RUNS = 31


def fail(msg):
    raise SystemExit(f"FATAL: {msg}")


def read_tsv(path):
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(header, line.rstrip("\n").split("\t"))) for line in fh if line.strip()]


def read_pins(path, keep_only=True):
    rows = read_tsv(path)
    for r in rows:
        for k in ("size_bytes", "footer_bytes", "num_rows", "row_groups", "chunk_bytes", "num_nodes"):
            r[k] = int(r[k])
    return [r for r in rows if r["decision"] == "keep"] if keep_only else rows


def read_chunks(path):
    out = {}
    for r in read_tsv(path):
        out.setdefault(r["run"], []).append(
            (int(r["row_group"]), r["column"], int(r["offset"]), int(r["length"]),
             "" if r["sha256"] == "-" else r["sha256"]))
    return out


def run_dir(root, run):
    return os.path.join(root, "downloads", DATASET_ID, "runs", run)


def chunk_name(rg, col):
    return f"rg{rg}.{col}.chunk"


def short_host(node):
    return node.split(".")[0]


# ------------------------------------------------------------- run decoding --


def load_run(root, pin, chunk_rows):
    """Check footer + chunk pins and decode node/gpu/power_w for all row groups."""
    run = pin["run"]
    d = run_dir(root, run)
    footer = open(os.path.join(d, "footer.bin"), "rb").read()
    if len(footer) != pin["footer_bytes"] or hashlib.sha256(footer).hexdigest() != pin["footer_sha256"]:
        fail(f"{run}: footer.bin does not match its pinned size/sha256")
    meta = P.read_footer(footer)
    if meta.get(6, b"").decode() != CREATED_BY:
        fail(f"{run}: writer {meta.get(6)!r} != {CREATED_BY}")
    leaves = P.schema_leaves(meta)
    if [(k, v[0]) for k, v in leaves.items()] != SCHEMA:
        fail(f"{run}: schema {leaves} differs from the gpu_power_50hz contract")
    if meta[3] != pin["num_rows"]:
        fail(f"{run}: num_rows {meta[3]} != pinned {pin['num_rows']}")
    rgs = P.column_chunks(meta, COLUMNS)
    if len(rgs) != pin["row_groups"]:
        fail(f"{run}: {len(rgs)} row groups != pinned {pin['row_groups']}")
    pinned = {(rg, col): (off, ln, sha) for rg, col, off, ln, sha in chunk_rows}
    if len(pinned) != len(rgs) * len(COLUMNS):
        fail(f"{run}: chunks.tsv lists {len(pinned)} chunks, footer has {len(rgs) * len(COLUMNS)}")
    cols = {"node": [], "gpu": array("q"), "power_w": array("d")}
    for rg, (rg_rows, infos) in enumerate(rgs):
        for col in COLUMNS:
            info = infos[col]
            off, ln, sha = pinned.get((rg, col)) or fail(f"{run}: rg{rg} {col} not in chunks.tsv")
            if (info["start"], info["length"]) != (off, ln):
                fail(f"{run}: rg{rg} {col} footer range {info['start']}+{info['length']} != pinned {off}+{ln}")
            if info["codec"] not in (0, 6):
                fail(f"{run}: rg{rg} {col} codec {info['codec']}")
            if info["num_values"] != rg_rows:
                fail(f"{run}: rg{rg} {col} num_values {info['num_values']} != rows {rg_rows}")
            if info["null_count"] not in (0, None):
                fail(f"{run}: rg{rg} {col} footer null_count {info['null_count']}")
            buf = open(os.path.join(d, chunk_name(rg, col)), "rb").read()
            if len(buf) != ln:
                fail(f"{run}: rg{rg} {col} chunk has {len(buf)} bytes, expected {ln}")
            if sha and hashlib.sha256(buf).hexdigest() != sha:
                fail(f"{run}: rg{rg} {col} chunk sha256 mismatch")
            defs, vals = P.decode_chunk(buf, info, leaves[col][1])
            if len(defs) != rg_rows or defs.count(1) != rg_rows:
                fail(f"{run}: rg{rg} {col} has nulls or a short column")
            if col == "power_w":
                lo, hi = min(vals), max(vals)
                if (struct.pack("<d", lo), struct.pack("<d", hi)) != (info["min_value"], info["max_value"]):
                    fail(f"{run}: rg{rg} power_w decoded min/max {lo}/{hi} != footer statistics")
            elif col == "gpu":
                lo, hi = min(vals), max(vals)
                if (struct.pack("<q", lo), struct.pack("<q", hi)) != (info["min_value"], info["max_value"]):
                    fail(f"{run}: rg{rg} gpu decoded min/max != footer statistics")
            cols[col].extend(vals)
    n = pin["num_rows"]
    if any(len(cols[c]) != n for c in COLUMNS):
        fail(f"{run}: decoded column lengths differ from num_rows")
    return cols


def to_mw_build(power_w, run):
    """mW = round(W * 1000); the source value must be exactly representable as
    an integer number of milliwatts (|W*1000 - mW| < 1e-6 and mW/1000 == W)."""
    memo = {}
    out = array("I")
    for x in power_w:
        m = memo.get(x)
        if m is None:
            m = round(x * 1000.0)
            if abs(x * 1000.0 - m) >= 1e-6 or m / 1000.0 != x:
                fail(f"{run}: power_w {x!r} is not an exact milliwatt value")
            if not (0 < m < 2 ** 32) or not (MIN_MW <= m <= MAX_MW):
                fail(f"{run}: power {m} mW outside the plausibility window [{MIN_MW}, {MAX_MW}]")
            memo[x] = m
        out.append(m)
    return out


def to_mw_verify(power_w, run):
    """Independent conversion: exact decimal of the shortest repr, scaled by 1000."""
    table = {}
    for x in set(power_w):
        dec = Decimal(repr(x)).scaleb(3)
        if dec != dec.to_integral_value():
            fail(f"{run}: power_w {x!r} has sub-milliwatt digits")
        m = int(dec)
        if not (0 < m < 2 ** 32) or not (MIN_MW <= m <= MAX_MW):
            fail(f"{run}: power {m} mW outside the plausibility window")
        table[x] = m
    return array("I", (table[x] for x in power_w))


def split_build(cols, mw, pin):
    """Change-point split on (node, gpu); a key reappearing after a change is fatal."""
    run = pin["run"]
    blocks = []
    seen = set()
    start = 0
    nodes, gpus = cols["node"], cols["gpu"]
    n = len(gpus)
    for i in range(1, n + 1):
        if i == n or nodes[i] != nodes[start] or gpus[i] != gpus[start]:
            key = (nodes[start], gpus[start])
            if key in seen:
                fail(f"{run}: (node, gpu) block {key} reappears; rows are not contiguous per GPU")
            seen.add(key)
            blocks.append((key, mw[start:i]))
            start = i
    check_coverage(run, [k for k, _ in blocks], pin)
    return blocks


def split_verify(cols, mw, pin):
    """Independent split: row-index lists per key, each must be one contiguous range."""
    run = pin["run"]
    idx = {}
    order = []
    for i, key in enumerate(zip(cols["node"], cols["gpu"])):
        lst = idx.get(key)
        if lst is None:
            lst = idx[key] = [i, i]
            order.append(key)
        elif lst[1] != i - 1:
            fail(f"{run}: (node, gpu) {key} rows are not contiguous")
        else:
            lst[1] = i
    check_coverage(run, order, pin)
    return [(key, mw[idx[key][0] : idx[key][1] + 1]) for key in order]


def check_coverage(run, keys, pin):
    nodes = {}
    for node, gpu in keys:
        nodes.setdefault(node, set()).add(gpu)
    if len(nodes) != pin["num_nodes"]:
        fail(f"{run}: {len(nodes)} nodes in the trace, catalog num_nodes = {pin['num_nodes']}")
    hosts = {short_host(n.decode()) for n in nodes}
    if len(hosts) != len(nodes):
        fail(f"{run}: short host names collide")
    for node, g in nodes.items():
        if g != set(range(GPUS_PER_NODE)):
            fail(f"{run}: node {node.decode()} has GPUs {sorted(g)}")


def sample_checks(name, vals):
    n = len(vals)
    if n < MIN_SAMPLE_VALUES:
        fail(f"{name}: only {n} values")
    lo, hi = min(vals), max(vals)
    if hi - lo < MIN_RANGE_MW:
        fail(f"{name}: degenerate trace, range {lo}..{hi} mW")
    distinct = len(set(vals))
    if distinct < MIN_DISTINCT:
        fail(f"{name}: only {distinct} distinct values")
    return lo, hi, distinct


def sample_name(run, node, gpu):
    return f"{run}__{short_host(node)}__gpu{gpu}.bin"


def to_le(vals):
    a = array("I", vals)
    if a.itemsize != 4:
        fail("array('I') is not 32-bit on this platform")
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def index_row(rel, n, run, node, gpu, lo, hi, distinct, digest):
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel,
        "numeric_kind": "uint",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": 4 * n,
        "value_count": n,
        "run": run,
        "node": node,
        "gpu": gpu,
        "min": lo,
        "max": hi,
        "distinct_values": distinct,
        "sha256": digest,
    }


def median(counts):
    c = sorted(counts)
    k = len(c)
    return c[k // 2] if k % 2 else (c[k // 2 - 1] + c[k // 2]) / 2


def check_selection(root, pins_path):
    """Re-derive the keep set from the downloaded catalog/runs.parquet."""
    catalog = D.read_catalog(os.path.join(root, "downloads", DATASET_ID, "catalog", "runs.parquet"))
    all_pins = read_pins(pins_path, keep_only=False)
    if sorted(p["run"] for p in all_pins) != sorted(catalog):
        fail("pins.tsv runs differ from the catalog runs")
    for p in all_pins:
        dec = D.decision(catalog[p["run"]])
        if dec != p["decision"]:
            fail(f"{p['run']}: catalog decision {dec} != pinned {p['decision']}")
        if p["decision"] == "keep" and catalog[p["run"]]["num_nodes"] != p["num_nodes"]:
            fail(f"{p['run']}: num_nodes differs from catalog")
    keep = [p for p in all_pins if p["decision"] == "keep"]
    if len(keep) != EXPECTED_KEEP_RUNS:
        fail(f"{len(keep)} kept runs != {EXPECTED_KEEP_RUNS}")
    return keep


# ----------------------------------------------------------------- commands --


def cmd_preflight(args):
    pins = {p["run"]: p for p in read_pins(args.pins)}
    pin = pins.get(args.run) or fail(f"run {args.run} not pinned as keep")
    chunks = read_chunks(args.chunks)
    cols = load_run(args.data_root, pin, chunks.get(args.run, []))
    mw = to_mw_build(cols["power_w"], args.run)
    blocks = split_build(cols, mw, pin)
    for (node, gpu), vals in blocks:
        sample_checks(sample_name(args.run, node.decode(), gpu), vals)
    print(f"preflight_ok run={args.run} rows={pin['num_rows']} traces={len(blocks)} "
          f"mw={min(mw)}..{max(mw)}", flush=True)


def cmd_build(args):
    root = args.data_root
    pins = check_selection(root, args.pins)
    chunks = read_chunks(args.chunks)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(idir, exist_ok=True)
    for f in os.listdir(sdir):
        if f.endswith(".bin") or f.endswith(".tmp"):
            os.remove(os.path.join(sdir, f))
    rows = []
    for pin in pins:
        run = pin["run"]
        cols = load_run(root, pin, chunks.get(run, []))
        mw = to_mw_build(cols["power_w"], run)
        blocks = split_build(cols, mw, pin)
        nvals = 0
        for (node, gpu), vals in blocks:
            name = sample_name(run, node.decode(), gpu)
            lo, hi, distinct = sample_checks(name, vals)
            data = to_le(vals)
            tmp = os.path.join(sdir, name + ".tmp")
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, os.path.join(sdir, name))
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
            rows.append(index_row(rel, len(vals), run, node.decode(), gpu, lo, hi, distinct,
                                  hashlib.sha256(data).hexdigest()))
            nvals += len(vals)
        if nvals != pin["num_rows"]:
            fail(f"{run}: emitted {nvals} values != {pin['num_rows']} rows")
        print(f"run_ok {run} traces={len(blocks)} values={nvals} mw={min(mw)}..{max(mw)}", flush=True)
    rows.sort(key=lambda r: r["sample_path"])
    if len({r["sha256"] for r in rows}) != len(rows):
        fail("duplicate sample payloads")
    counts = [r["value_count"] for r in rows]
    med = median(counts)
    if med < MIN_MEDIAN_VALUES:
        fail(f"median sample size {med} < {MIN_MEDIAN_VALUES}")
    tmp = os.path.join(idir, "samples.jsonl.tmp")
    with open(tmp, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idir, "samples.jsonl"))
    total = sum(counts)
    print(f"build_ok runs={len(pins)} samples={len(rows)} values={total} bytes={4 * total} "
          f"median_values={med} min_values={min(counts)} max_values={max(counts)} "
          f"mw_min={min(r['min'] for r in rows)} mw_max={max(r['max'] for r in rows)}")


def cmd_verify(args):
    root = args.data_root
    pins = check_selection(root, args.pins)
    chunks = read_chunks(args.chunks)
    manifest = tomllib.load(open(args.manifest, "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1 or series[0].get("role") != "primary":
        fail(f"manifest must declare exactly one primary series {SERIES_ID}")
    series = series[0]
    if (series["numeric_kind"], series["bit_width"], series["endianness"]) != ("uint", 32, "little"):
        fail("manifest numeric type mismatch")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index = {}
    with open(os.path.join(root, "index", DATASET_ID, "samples.jsonl")) as fh:
        for line in fh:
            r = json.loads(line)
            if r["sample_path"] in index:
                fail(f"duplicate index row {r['sample_path']}")
            index[r["sample_path"]] = r
    expected = {}
    for pin in pins:
        run = pin["run"]
        cols = load_run(root, pin, chunks.get(run, []))
        mw = to_mw_verify(cols["power_w"], run)
        covered = 0
        for (node, gpu), vals in split_verify(cols, mw, pin):
            name = sample_name(run, node.decode(), gpu)
            lo, hi, distinct = sample_checks(name, vals)
            data = to_le(vals)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
            if rel in expected:
                fail(f"two traces map to {rel}")
            with open(os.path.join(root, rel), "rb") as fh:
                if fh.read() != data:
                    fail(f"{rel}: bytes differ from the re-derived trace")
            expected[rel] = index_row(rel, len(vals), run, node.decode(), gpu, lo, hi, distinct,
                                      hashlib.sha256(data).hexdigest())
            covered += len(vals)
        if covered != pin["num_rows"]:
            fail(f"{run}: traces cover {covered} of {pin['num_rows']} rows")
        print(f"verify_run_ok {run} values={covered}", flush=True)
    if set(index) != set(expected):
        fail(f"index/sample set mismatch: extra={sorted(set(index) - set(expected))[:3]} "
             f"missing={sorted(set(expected) - set(index))[:3]}")
    for rel, exp in expected.items():
        if index[rel] != exp:
            diff = {k: (index[rel].get(k), v) for k, v in exp.items() if index[rel].get(k) != v}
            fail(f"{rel}: index fields differ {diff}")
    on_disk = sorted(os.listdir(sdir))
    want = sorted(os.path.basename(r) for r in expected)
    if on_disk != want:
        fail(f"stray or missing sample files: {sorted(set(on_disk) ^ set(want))[:5]}")
    counts = [r["value_count"] for r in expected.values()]
    total = sum(counts)
    med = median(counts)
    if med < MIN_MEDIAN_VALUES or total < 10_000:
        fail(f"below floor: values={total} median={med}")
    if len({r["sha256"] for r in expected.values()}) != len(expected):
        fail("duplicate sample payloads")
    if series["sample_count"] != len(expected):
        fail(f"manifest sample_count {series['sample_count']} != {len(expected)}")
    if series["total_size_bytes"] != 4 * total:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != {4 * total}")
    if 4 * total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify_ok samples={len(expected)} values={total} bytes={4 * total} median_values={med} runs={len(pins)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("preflight", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--pins", required=True)
        p.add_argument("--chunks", required=True)
        if name == "preflight":
            p.add_argument("--run", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"preflight": cmd_preflight, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
