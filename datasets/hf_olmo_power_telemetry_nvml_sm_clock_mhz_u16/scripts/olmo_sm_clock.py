#!/usr/bin/env python3
"""Decode, convert, split, filter and verify the gpu_telemetry_20hz.sm_clock_mhz
timelines (NVIDIA B300, ai2/holmes).

Local inputs (written by download.sh) per kept run:
  downloads/<id>/runs/<run>/footer.bin            Parquet footer (FileMetaData + len + PAR1)
  downloads/<id>/runs/<run>/rg<k>.<column>.chunk  exact column-chunk bytes (dictionary page
                                                  included) of node, gpu, t_mono_ns and
                                                  sm_clock_mhz

Commands:
  preflight --run R   decode-check one run's downloaded pieces (download.sh)
  build               write one LE uint16 MHz sample per kept (run, node, gpu) timeline,
                      the index, and logs/<id>/excluded_timelines.tsv
  verify              independently re-derive every sample, byte-compare, recompute the
                      index and the exclusion set, check selection, stray files and
                      manifest counts

Policies (identical in build and verify, implemented twice):
  * nulls: sm_clock_mhz rows whose definition level is 0 are missing and are
    DROPPED (never filled); their count is recorded per sample (the pinned
    revision has none: footer null_count 0 everywhere). A null node, gpu or
    t_mono_ns is fatal.
  * values: every present sm_clock_mhz must be an exact integer in
    [MIN_MHZ, MAX_MHZ] (so it fits uint16); any fractional value is fatal.
  * order: rows are taken in file order; a new timeline starts at each
    (node, gpu) change and a key that reappears is fatal; t_mono_ns must be
    strictly increasing inside every timeline (no sorting is ever applied) and
    the median sampling step must lie in [45, 55] ms (native 20 Hz).
  * fill rule: a timeline whose most frequent clock value covers >=
    FILL_SHARE of its values is EXCLUDED (not emitted) and listed in
    logs/<id>/excluded_timelines.tsv; this removes GPUs that sat at the
    2032 MHz boost ceiling for almost the whole job (no power capping, e.g.
    the Llama-3-70B TP8 and OLMoE3-296B runs).
"""

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
from array import array
from collections import Counter
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import discover_pins as D  # noqa: E402
import olmopq as P  # noqa: E402

DATASET_ID = "hf_olmo_power_telemetry_nvml_sm_clock_mhz_u16"
SERIES_ID = "sm_clock_mhz_u16"
COLUMNS = ["node", "gpu", "t_mono_ns", "sm_clock_mhz"]
SCHEMA = [("run", P.BYTE_ARRAY), ("node", P.BYTE_ARRAY), ("rack_id", P.BYTE_ARRAY), ("gpu", P.INT64),
          ("t_mono_ns", P.INT64), ("t_wall_ns", P.INT64), ("t_rel_s", P.DOUBLE),
          ("energy_power_w", P.DOUBLE), ("power_instant_w", P.DOUBLE), ("power_1s_avg_w", P.DOUBLE),
          ("energy_j", P.DOUBLE), ("hbm_power_w", P.DOUBLE), ("sm_clock_mhz", P.DOUBLE),
          ("pstate", P.INT64), ("clock_event_reasons", P.INT64),
          ("throttle_power_frac", P.DOUBLE), ("throttle_thermal_frac", P.DOUBLE),
          ("throttle_board_limit_frac", P.DOUBLE), ("throttle_reliability_frac", P.DOUBLE),
          ("throttle_hw_power_brake_frac", P.DOUBLE), ("throttle_hw_thermal_frac", P.DOUBLE),
          ("throttle_sw_thermal_frac", P.DOUBLE)]
CREATED_BY = "parquet-cpp-arrow version 26.0.1"
GPUS_PER_NODE = 8
# B300 SM clock window seen in every footer: 120 MHz (idle floor) .. 2032 MHz
# (boost ceiling). A small margin is allowed; anything outside is fatal.
MIN_MHZ = 100
MAX_MHZ = 2100
assert MAX_MHZ <= 65535
FILL_SHARE = 0.80
MIN_STEP_NS = 45_000_000
MAX_STEP_NS = 55_000_000
MIN_SAMPLE_VALUES = 5_000       # > 250 s at 20 Hz; real timelines are 16-45 min
MIN_DISTINCT = 5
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
    """Check footer + chunk pins and decode the four columns of all row groups.

    Returns {"node": [bytes], "gpu": array q, "t_mono_ns": array q,
    "sm_clock_mhz": list of float or None (definition level 0)}.
    """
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
        fail(f"{run}: schema {leaves} differs from the gpu_telemetry_20hz contract")
    if meta[3] != pin["num_rows"]:
        fail(f"{run}: num_rows {meta[3]} != pinned {pin['num_rows']}")
    rgs = P.column_chunks(meta, COLUMNS)
    if len(rgs) != pin["row_groups"]:
        fail(f"{run}: {len(rgs)} row groups != pinned {pin['row_groups']}")
    pinned = {(rg, col): (off, ln, sha) for rg, col, off, ln, sha in chunk_rows}
    if len(pinned) != len(rgs) * len(COLUMNS):
        fail(f"{run}: chunks.tsv lists {len(pinned)} chunks, footer has {len(rgs) * len(COLUMNS)}")
    cols = {"node": [], "gpu": array("q"), "t_mono_ns": array("q"), "sm_clock_mhz": []}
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
            buf = open(os.path.join(d, chunk_name(rg, col)), "rb").read()
            if len(buf) != ln:
                fail(f"{run}: rg{rg} {col} chunk has {len(buf)} bytes, expected {ln}")
            if sha and hashlib.sha256(buf).hexdigest() != sha:
                fail(f"{run}: rg{rg} {col} chunk sha256 mismatch")
            defs, vals = P.decode_chunk(buf, info, leaves[col][1])
            if len(defs) != rg_rows:
                fail(f"{run}: rg{rg} {col} decoded {len(defs)} rows != {rg_rows}")
            nulls = rg_rows - defs.count(1)
            if info["null_count"] is not None and info["null_count"] != nulls:
                fail(f"{run}: rg{rg} {col} decoded {nulls} nulls != footer null_count {info['null_count']}")
            if col == "sm_clock_mhz":
                if vals:
                    lo, hi = min(vals), max(vals)
                    if (struct.pack("<d", lo), struct.pack("<d", hi)) != (info["min_value"], info["max_value"]):
                        fail(f"{run}: rg{rg} sm_clock_mhz decoded min/max {lo}/{hi} != footer statistics")
                it = iter(vals)
                cols[col].extend(next(it) if f else None for f in defs)
                continue
            if nulls:
                fail(f"{run}: rg{rg} {col} has {nulls} nulls")
            if col in ("gpu", "t_mono_ns"):
                lo, hi = min(vals), max(vals)
                if (struct.pack("<q", lo), struct.pack("<q", hi)) != (info["min_value"], info["max_value"]):
                    fail(f"{run}: rg{rg} {col} decoded min/max != footer statistics")
            cols[col].extend(vals)
    n = pin["num_rows"]
    if any(len(cols[c]) != n for c in COLUMNS):
        fail(f"{run}: decoded column lengths differ from num_rows")
    return cols


# --------------------------------------------------------------- conversion --


def mhz_build(x, memo, run):
    m = memo.get(x)
    if m is None:
        m = int(x)
        if float(m) != x:
            fail(f"{run}: sm_clock_mhz {x!r} is not an integer")
        if not (MIN_MHZ <= m <= MAX_MHZ):
            fail(f"{run}: sm_clock_mhz {m} outside [{MIN_MHZ}, {MAX_MHZ}]")
        memo[x] = m
    return m


def mhz_verify(x, run):
    dec = Decimal(repr(x))
    if dec != dec.to_integral_value():
        fail(f"{run}: sm_clock_mhz {x!r} has a fractional part")
    m = int(dec)
    if not (MIN_MHZ <= m <= MAX_MHZ) or not (0 <= m <= 65535):
        fail(f"{run}: sm_clock_mhz {m} outside the B300 window")
    return m


# ---------------------------------------------------------- build splitting --


def split_build(cols, pin):
    """Change-point split on (node, gpu); returns [(key, start, end)]."""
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
            blocks.append((key, start, i))
            start = i
    check_coverage(run, [k for k, _, _ in blocks], pin)
    return blocks


def timeline_build(cols, a, b, run, name):
    """Order/cadence checks, null drop, integer conversion for rows [a, b)."""
    t = cols["t_mono_ns"]
    steps = [t[i + 1] - t[i] for i in range(a, b - 1)]
    if not steps or min(steps) <= 0:
        fail(f"{name}: t_mono_ns is not strictly increasing")
    steps.sort()
    med = steps[len(steps) // 2]
    if not (MIN_STEP_NS <= med <= MAX_STEP_NS):
        fail(f"{name}: median sampling step {med} ns is not ~50 ms")
    memo = {}
    vals = array("H")
    nulls = 0
    for x in cols["sm_clock_mhz"][a:b]:
        if x is None:
            nulls += 1
            continue
        vals.append(mhz_build(x, memo, run))
    return vals, nulls, med, steps[-1]


# --------------------------------------------------------- verify splitting --


def split_verify(cols, pin):
    """Independent split: per-key [first, last] row ranges that must be contiguous."""
    run = pin["run"]
    idx = {}
    order = []
    for i, key in enumerate(zip(cols["node"], cols["gpu"])):
        lst = idx.get(key)
        if lst is None:
            idx[key] = [i, i]
            order.append(key)
        elif lst[1] != i - 1:
            fail(f"{run}: (node, gpu) {key} rows are not contiguous")
        else:
            lst[1] = i
    check_coverage(run, order, pin)
    return [(key, idx[key][0], idx[key][1] + 1) for key in order]


def timeline_verify(cols, a, b, run, name):
    t = list(cols["t_mono_ns"][a:b])
    if len(t) < 2 or t != sorted(set(t)):
        fail(f"{name}: t_mono_ns is not strictly increasing")
    diffs = sorted(y - x for x, y in zip(t, t[1:]))
    med = diffs[len(diffs) // 2]
    if not (MIN_STEP_NS <= med <= MAX_STEP_NS):
        fail(f"{name}: median sampling step {med} ns is not ~50 ms")
    raw = cols["sm_clock_mhz"][a:b]
    present = [x for x in raw if x is not None]
    table = {x: mhz_verify(x, run) for x in set(present)}
    return array("H", [table[x] for x in present]), len(raw) - len(present), med, diffs[-1]


def check_coverage(run, keys, pin):
    nodes = {}
    for node, gpu in keys:
        nodes.setdefault(node, set()).add(gpu)
    if len(nodes) != pin["num_nodes"]:
        fail(f"{run}: {len(nodes)} nodes in the table, catalog num_nodes = {pin['num_nodes']}")
    hosts = {short_host(n.decode()) for n in nodes}
    if len(hosts) != len(nodes):
        fail(f"{run}: short host names collide")
    for node, g in nodes.items():
        if g != set(range(GPUS_PER_NODE)):
            fail(f"{run}: node {node.decode()} has GPUs {sorted(g)}")


# ------------------------------------------------------------ sample stats --


def stats(vals):
    c = Counter(vals)
    mode, mc = max(c.items(), key=lambda kv: (kv[1], -kv[0]))
    return min(vals), max(vals), len(c), mode, mc


def sample_checks(name, vals):
    """Returns (excluded_by_fill_rule, (lo, hi, distinct, mode, mode_count)).

    The fill rule is applied first, so a constant timeline is excluded (mode
    share 1.0), never emitted; the degeneracy floor applies to kept timelines.
    """
    n = len(vals)
    if n < MIN_SAMPLE_VALUES:
        fail(f"{name}: only {n} values")
    st = stats(vals)
    lo, hi, distinct, mode, mc = st
    if mc >= FILL_SHARE * n:
        return True, st
    if distinct < MIN_DISTINCT or lo == hi:
        fail(f"{name}: degenerate timeline ({distinct} distinct values)")
    return False, st


def sample_name(run, node, gpu):
    return f"{run}__{short_host(node)}__gpu{gpu}.bin"


def to_le(vals):
    a = array("H", vals)
    if a.itemsize != 2:
        fail("array('H') is not 16-bit on this platform")
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def index_row(rel, n, run, node, gpu, lo, hi, distinct, mode, mc, nulls, med, gap, digest):
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel,
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": 2 * n,
        "value_count": n,
        "run": run,
        "node": node,
        "gpu": gpu,
        "min": lo,
        "max": hi,
        "distinct_values": distinct,
        "mode_value": mode,
        "mode_share": round(mc / n, 6),
        "nulls_dropped": nulls,
        "median_step_ns": med,
        "max_step_ns": gap,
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


EXCL_HEADER = "run\tnode\tgpu\tvalue_count\tmode_value\tmode_share\n"


def excl_line(run, node, gpu, n, mode, mc):
    return f"{run}\t{node}\t{gpu}\t{n}\t{mode}\t{mc / n:.6f}\n"


# ----------------------------------------------------------------- commands --


def cmd_preflight(args):
    pins = {p["run"]: p for p in read_pins(args.pins)}
    pin = pins.get(args.run) or fail(f"run {args.run} not pinned as keep")
    chunks = read_chunks(args.chunks)
    cols = load_run(args.data_root, pin, chunks.get(args.run, []))
    blocks = split_build(cols, pin)
    kept = excluded = nulls_total = 0
    for (node, gpu), a, b in blocks:
        name = sample_name(args.run, node.decode(), gpu)
        vals, nulls, _, _ = timeline_build(cols, a, b, args.run, name)
        nulls_total += nulls
        if sample_checks(name, vals)[0]:
            excluded += 1
        else:
            kept += 1
    print(f"preflight_ok run={args.run} rows={pin['num_rows']} timelines={len(blocks)} "
          f"kept={kept} fill_excluded={excluded} nulls={nulls_total}", flush=True)


def cmd_build(args):
    root = args.data_root
    pins = check_selection(root, args.pins)
    chunks = read_chunks(args.chunks)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    ldir = os.path.join(root, "logs", DATASET_ID)
    for p in (sdir, idir, ldir):
        os.makedirs(p, exist_ok=True)
    for f in os.listdir(sdir):
        if f.endswith(".bin") or f.endswith(".tmp"):
            os.remove(os.path.join(sdir, f))
    rows = []
    excl = []
    for pin in pins:
        run = pin["run"]
        cols = load_run(root, pin, chunks.get(run, []))
        blocks = split_build(cols, pin)
        nvals = nrun = nexcl = 0
        for (node, gpu), a, b in blocks:
            name = sample_name(run, node.decode(), gpu)
            vals, nulls, med, gap = timeline_build(cols, a, b, run, name)
            if len(vals) + nulls != b - a:
                fail(f"{name}: row accounting error")
            is_fill, (lo, hi, distinct, mode, mc) = sample_checks(name, vals)
            if is_fill:
                excl.append(excl_line(run, node.decode(), gpu, len(vals), mode, mc))
                nexcl += 1
                continue
            data = to_le(vals)
            tmp = os.path.join(sdir, name + ".tmp")
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, os.path.join(sdir, name))
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
            rows.append(index_row(rel, len(vals), run, node.decode(), gpu, lo, hi, distinct, mode, mc,
                                  nulls, med, gap, hashlib.sha256(data).hexdigest()))
            nvals += len(vals)
            nrun += 1
        print(f"run_ok {run} timelines={len(blocks)} kept={nrun} fill_excluded={nexcl} values={nvals}",
              flush=True)
    rows.sort(key=lambda r: r["sample_path"])
    if not rows:
        fail("no samples")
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
    with open(os.path.join(ldir, "excluded_timelines.tsv"), "w") as fh:
        fh.write(EXCL_HEADER)
        fh.writelines(excl)
    total = sum(counts)
    print(f"build_ok runs={len(pins)} samples={len(rows)} fill_excluded={len(excl)} values={total} "
          f"bytes={2 * total} median_values={med} min_values={min(counts)} max_values={max(counts)} "
          f"mhz_min={min(r['min'] for r in rows)} mhz_max={max(r['max'] for r in rows)} "
          f"nulls_dropped={sum(r['nulls_dropped'] for r in rows)} "
          f"max_mode_share={max(r['mode_share'] for r in rows)}")


def cmd_verify(args):
    root = args.data_root
    pins = check_selection(root, args.pins)
    chunks = read_chunks(args.chunks)
    manifest = tomllib.load(open(args.manifest, "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1 or series[0].get("role") != "primary":
        fail(f"manifest must declare exactly one primary series {SERIES_ID}")
    series = series[0]
    if (series["numeric_kind"], series["bit_width"], series["endianness"]) != ("uint", 16, "little"):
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
    excl = []
    for pin in pins:
        run = pin["run"]
        cols = load_run(root, pin, chunks.get(run, []))
        covered = 0
        for (node, gpu), a, b in split_verify(cols, pin):
            name = sample_name(run, node.decode(), gpu)
            vals, nulls, med, gap = timeline_verify(cols, a, b, run, name)
            covered += len(vals) + nulls
            if len(vals) < MIN_SAMPLE_VALUES:
                fail(f"{name}: only {len(vals)} values")
            c = Counter(vals)
            top = max(c.values())
            mode = min(v for v, k in c.items() if k == top)
            if top / len(vals) >= FILL_SHARE:
                excl.append(excl_line(run, node.decode(), gpu, len(vals), mode, top))
                continue
            if len(c) < MIN_DISTINCT:
                fail(f"{name}: degenerate timeline")
            data = to_le(vals)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
            if rel in expected:
                fail(f"two timelines map to {rel}")
            with open(os.path.join(root, rel), "rb") as fh:
                if fh.read() != data:
                    fail(f"{rel}: bytes differ from the re-derived timeline")
            expected[rel] = index_row(rel, len(vals), run, node.decode(), gpu, min(c), max(c), len(c),
                                      mode, top, nulls, med, gap, hashlib.sha256(data).hexdigest())
        if covered != pin["num_rows"]:
            fail(f"{run}: timelines cover {covered} of {pin['num_rows']} rows")
        print(f"verify_run_ok {run} rows={covered}", flush=True)
    if set(index) != set(expected):
        fail(f"index/sample set mismatch: extra={sorted(set(index) - set(expected))[:3]} "
             f"missing={sorted(set(expected) - set(index))[:3]}")
    for rel, exp in expected.items():
        if index[rel] != exp:
            diff = {k: (index[rel].get(k), v) for k, v in exp.items() if index[rel].get(k) != v}
            fail(f"{rel}: index fields differ {diff}")
    excl_path = os.path.join(root, "logs", DATASET_ID, "excluded_timelines.tsv")
    if open(excl_path).read() != EXCL_HEADER + "".join(excl):
        fail("excluded_timelines.tsv differs from the re-derived fill-rule exclusions")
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
    if series["total_size_bytes"] != 2 * total:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != {2 * total}")
    if 2 * total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify_ok samples={len(expected)} fill_excluded={len(excl)} values={total} bytes={2 * total} "
          f"median_values={med} runs={len(pins)}")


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
