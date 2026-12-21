#!/usr/bin/env python3
"""Independently re-derive the NREL Eagle wallclock_req / run_time samples.

Decoder differs from build_eagle.py: the bzip2 stream is decoded by the
external `bzip2 -dc` tool (falls back to the stdlib bz2 decompressor object if
the tool is absent), lines are split by bytes.split(b",") (csv module only for
lines containing a quote), numbers are parsed by regex with a float fallback,
and samples are packed with struct '<I'. Every sample must be byte-identical;
index fields, missing-value accounting, month retention, degeneracy and
manifest totals are re-checked.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import tomllib
from collections import Counter, defaultdict

DATASET_ID = "nrel_oedi_eagle_hpc_job_wallclock_runtime_s_u32"
HEADER = (b"job_id,user,account,partition,qos,wallclock_req,nodes_req,processors_req,"
          b"gpus_req,mem_req,submit_time,start_time,end_time,run_time,state,name,"
          b"work_dir,submit_line")
NCOL = 18
TERMINAL = {b"COMPLETED", b"FAILED", b"CANCELLED", b"TIMEOUT", b"OUT_OF_MEMORY",
            b"NODE_FAIL", b"PREEMPTED", b"BOOT_FAIL", b"DEADLINE"}
SERIES = ("wallclock_req_s_u32", "run_time_s_u32")
INT_RE = re.compile(rb"^(\d+)(?:\.0*)?$")
SUBMIT_RE = re.compile(rb"^(\d{4}-\d{2})-\d{2} \d{2}:\d{2}:\d{2}$")
MONTH_KEEP_FRACTION = 0.05
MIN_VALUES_PER_SAMPLE = 1000
MAX_MALFORMED_FRACTION = 1e-5
U32_MAX = 4294967295


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def parse(field: bytes):
    if field == b"":
        return "blank", None
    m = INT_RE.match(field)
    if m:
        v = int(m.group(1))
        return ("overflow", None) if v > U32_MAX else ("ok", v)
    try:
        f = float(field)
    except ValueError:
        fail(f"unparseable numeric {field!r}")
    if math.isnan(f) or math.isinf(f):
        return "nonfinite", None
    if f < 0:
        return "negative", None
    if f != math.floor(f):
        return "nonintegral", None
    v = int(f)
    return ("overflow", None) if v > U32_MAX else ("ok", v)


def lines_of(path: str):
    if shutil.which("bzip2"):
        proc = subprocess.Popen(["bzip2", "-dc", path], stdout=subprocess.PIPE, bufsize=1 << 20)
        yield from proc.stdout
        proc.stdout.close()
        if proc.wait() != 0:
            fail(f"bzip2 -dc exited {proc.returncode}")
        print("decoder=bzip2-cli")
    else:
        import bz2
        dec = bz2.BZ2Decompressor()
        tail = b""
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    break
                buf = tail + dec.decompress(chunk)
                parts = buf.split(b"\n")
                tail = parts.pop()
                for p in parts:
                    yield p + b"\n"
        if tail:
            yield tail
        print("decoder=bz2-object-fallback")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv-bz2", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = args.data_root

    vals = {s: defaultdict(list) for s in SERIES}
    skips = {s: defaultdict(Counter) for s in SERIES}
    month_rows = Counter()
    total = malformed = bad_submit = 0
    it = lines_of(args.csv_bz2)
    first = next(it).rstrip(b"\r\n")
    if first != HEADER:
        fail(f"unexpected header {first!r}")
    for raw in it:
        line = raw.rstrip(b"\r\n")
        total += 1
        if not line:  # csv.reader yields [] here; build counts it malformed
            malformed += 1
            continue
        if b'"' in line:
            f = [x.encode("utf-8") for x in next(csv.reader([line.decode("utf-8")]))]
        else:
            f = line.split(b",")
        if len(f) != NCOL:
            malformed += 1
            continue
        m = SUBMIT_RE.match(f[10])
        if not m:
            bad_submit += 1
            continue
        month = m.group(1).decode()
        month_rows[month] += 1
        cat, v = parse(f[5])
        if cat == "ok":
            vals["wallclock_req_s_u32"][month].append(v)
        else:
            skips["wallclock_req_s_u32"][month][cat] += 1
        st = f[14].split()
        state = st[0] if st else b""
        if state in TERMINAL and not f[12].strip():
            skips["run_time_s_u32"][month]["no_end_time"] += 1
        elif state in TERMINAL:
            cat, v = parse(f[13])
            if cat == "ok":
                vals["run_time_s_u32"][month].append(v)
            else:
                skips["run_time_s_u32"][month][cat] += 1
        else:
            skips["run_time_s_u32"][month]["state_" + (state.decode() or "BLANK")] += 1

    if malformed > MAX_MALFORMED_FRACTION * total or bad_submit > MAX_MALFORMED_FRACTION * total:
        fail(f"malformed={malformed} bad_submit={bad_submit} of {total}")
    med = statistics.median(month_rows.values())
    kept = sorted(m for m in month_rows if month_rows[m] >= MONTH_KEEP_FRACTION * med)
    print(f"rows={total} months={len(month_rows)} kept={len(kept)} median_month_rows={med}")

    stats = json.load(open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")))
    if stats["source_rows"] != total or stats["kept_months"] != kept:
        fail("ingest_stats source_rows/kept_months disagree with re-derivation")

    index = [json.loads(l) for l in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"))]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    manifest = tomllib.load(open(args.manifest, "rb"))
    mseries = {s["id"]: s for s in manifest["series"]}

    expected_paths = set()
    primary_bytes = 0
    for s in SERIES:
        n_bytes = 0
        sizes = []
        for month in kept:
            v = vals[s][month]
            if len(v) < MIN_VALUES_PER_SAMPLE:
                fail(f"{s} {month}: {len(v)} values < {MIN_VALUES_PER_SAMPLE}")
            lo, hi = min(v), max(v)
            if lo == hi:
                fail(f"{s} {month}: constant sample")
            payload = struct.pack(f"<{len(v)}I", *v)
            rel = f"samples/{DATASET_ID}/{s}/{month}.u32"
            expected_paths.add(rel)
            with open(os.path.join(root, rel), "rb") as fh:
                got = fh.read()
            if got != payload:
                fail(f"{rel}: bytes differ from re-derivation")
            r = by_path.get(rel)
            if r is None:
                fail(f"{rel} missing from index")
            cnt = Counter(v)
            mode_n = cnt.most_common(1)[0][1]
            checks = {
                "dataset_id": DATASET_ID, "series_id": s, "numeric_kind": "uint",
                "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(payload), "value_count": len(v),
                "submit_month": month, "source_rows_in_month": month_rows[month],
                "skipped": dict(sorted(skips[s][month].items())),
                "min": lo, "max": hi, "distinct": len(cnt),
                "mode_fraction": round(mode_n / len(v), 6),
                "values_above_u16": sum(1 for x in v if x > 65535),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
            for k, want in checks.items():
                if r.get(k) != want:
                    fail(f"{rel}: index {k}={r.get(k)!r} expected {want!r}")
            if len(cnt) < 2:
                fail(f"{rel}: degenerate")
            n_bytes += len(payload)
            sizes.append(len(v))
        ms = mseries.get(s)
        if ms is None or ms.get("role") != "primary":
            fail(f"manifest lacks primary series {s}")
        if ms["sample_count"] != len(kept) or ms["total_size_bytes"] != n_bytes:
            fail(f"manifest {s}: sample_count/total_size_bytes {ms['sample_count']}/"
                 f"{ms['total_size_bytes']} != realized {len(kept)}/{n_bytes}")
        if statistics.median(sizes) < 1000:
            fail(f"{s}: median sample below 1,000 values")
        primary_bytes += n_bytes
        print(f"series={s} samples={len(kept)} values={sum(sizes)} bytes={n_bytes} "
              f"median={statistics.median(sizes)} skipped={dict(sum((skips[s][m] for m in kept), Counter()))}")

    if set(by_path) != expected_paths:
        fail(f"index rows without matching re-derived sample: {sorted(set(by_path) - expected_paths)[:5]}")
    on_disk = set()
    sroot = os.path.join(root, "samples", DATASET_ID)
    for dp, _, fns in os.walk(sroot):
        for fn in fns:
            on_disk.add(os.path.relpath(os.path.join(dp, fn), root))
    if on_disk != expected_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")
    if primary_bytes > 1_000_000_000:
        fail("primary bytes exceed 1e9")
    print(f"verify_ok samples={len(expected_paths)} primary_bytes={primary_bytes}")


if __name__ == "__main__":
    main()
