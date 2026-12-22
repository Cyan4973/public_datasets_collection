#!/usr/bin/env python3
"""Independently re-derive and check the SV-COMP peak-memory samples.

Usage: verify_svcomp.py <resources.tsv> <results_dir> <data_root> <dataset_id> <manifest.toml>

Uses a different decoder from the build: the bzip2 CLI and regular
expressions over the XML text (no ElementTree), struct '<Q' packing, and its
own grouping code. Checks byte equality of every sample, every index field,
the same missing-value policy (runs without a memory column skipped; files
whose memlimit is not 15000000000B dropped), the 4096-byte lattice, the
median floor, non-constant samples, manifest counts and stray files.
"""
import csv
import hashlib
import json
import os
import re
import statistics
import struct
import subprocess
import sys
import tomllib

SERIES_ID = "peak_memory_bytes_u64"
MEMLIMIT = "15000000000B"
NAME_RE = re.compile(r"^([^.]+(?:\.[^.]+)*?)\.(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.results\.([^.]+)\.(.+?)\.xml\.bz2(?:\.(?:fixed|merged)\.xml\.bz2)?$")
RESULT_RE = re.compile(r"<result\b([^>]*)>")
ATTR_RE = re.compile(r'([A-Za-z_][\w.-]*)="([^"]*)"')
RUN_RE = re.compile(r"<run\b[^>]*?(/>|>(.*?)</run>)", re.S)
COL_RE = re.compile(r"<column\b([^>]*?)/?>")


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def decode(path):
    out = subprocess.run(["bzip2", "-dc", path], check=True, capture_output=True).stdout
    return out.decode("utf-8")


def file_values(text, name, rundef, taskset, tool, ts):
    m = RESULT_RE.search(text)
    if not m:
        fail(f"{name}: no <result> element")
    attrs = dict(ATTR_RE.findall(m.group(1)))
    if attrs.get("name") != f"{rundef}.{taskset}" or attrs.get("benchmarkname") != tool:
        fail(f"{name}: header name/benchmarkname mismatch")
    if attrs.get("date", "")[:19].replace(" ", "_").replace(":", "-") != ts:
        fail(f"{name}: header date {attrs.get('date')!r} vs {ts}")
    if attrs.get("memlimit") != MEMLIMIT:
        return None, attrs, 0, 0
    vals = []
    runs = 0
    nomem = 0
    for rm in RUN_RE.finditer(text):
        runs += 1
        body = rm.group(2) or ""
        mems = []
        for cm in COL_RE.finditer(body):
            ca = dict(ATTR_RE.findall(cm.group(1)))
            if ca.get("title") == "memory":
                mems.append(ca.get("value", ""))
        if not mems:
            nomem += 1
            continue
        if len(mems) != 1 or not re.fullmatch(r"\d+B", mems[0]):
            fail(f"{name}: bad memory column(s) {mems}")
        v = int(mems[0][:-1])
        if v % 4096 or not (0 < v < 2**64):
            fail(f"{name}: memory {v} off the 4096-byte lattice or out of range")
        vals.append(v)
    if runs == 0:
        fail(f"{name}: no runs")
    return vals, attrs, runs, nomem


def main():
    res_path, results_dir, data_root, dataset_id, manifest_path = sys.argv[1:6]
    rows = list(csv.DictReader(open(res_path, encoding="utf-8"), delimiter="\t"))
    if not rows:
        fail("empty resources.tsv")
    # Independent grouping: execution = (year, tool, timestamp).
    execs = {}
    for r in rows:
        m = NAME_RE.match(r["name"])
        if not m:
            fail(f"unparseable name {r['name']}")
        tool, ts, rundef, taskset = m.groups()
        key = (r["year"], tool, ts)
        execs.setdefault(key, []).append((int(r["seq"]), rundef, taskset, r))
    years_tools = {}
    for (y, t, ts) in execs:
        years_tools.setdefault((y, t), []).append(ts)
    if any(len(v) != 1 for v in years_tools.values()):
        fail("a tool has several execution timestamps in one year")
    ordered = sorted(execs.items(), key=lambda kv: (kv[0][0], min(s for s, *_ in kv[1])))

    index_path = os.path.join(data_root, "index", dataset_id, "samples.jsonl")
    idx = [json.loads(l) for l in open(index_path, encoding="utf-8")]
    by_path = {r["sample_path"]: r for r in idx}
    if len(by_path) != len(idx):
        fail("duplicate sample_path in index")

    expected_paths = set()
    file_counts = []
    total_bytes = 0
    total_values = 0
    nomem_all = 0
    dropped = 0
    for (year, tool, ts), items in ordered:
        rd_first = {}
        for s, rd, tsk, r in items:
            rd_first[rd] = min(rd_first.get(rd, 1 << 30), s)
        items.sort(key=lambda it: (rd_first[it[1]], it[0]))
        vals = []
        nomem = 0
        runs = 0
        first_attrs = None
        rds = []
        kept_files = []
        for s, rd, tsk, r in items:
            p = os.path.join(results_dir, year, r["name"])
            if os.path.getsize(p) != int(r["size_bytes"]):
                fail(f"size mismatch {p}")
            if r["sha256"] not in ("", "-"):
                if hashlib.sha256(open(p, "rb").read()).hexdigest() != r["sha256"]:
                    fail(f"sha256 mismatch {p}")
            v, attrs, nr, nm = file_values(decode(p), r["name"], rd, tsk, tool, ts)
            if first_attrs is None:
                first_attrs = attrs
            if v is None:
                dropped += 1
                continue
            vals.extend(v)
            kept_files.append(r["name"])
            file_counts.append(len(v))
            runs += nr
            nomem += nm
            if v and rd not in rds:
                rds.append(rd)
        nomem_all += nomem
        if not vals:
            continue
        rel = f"samples/{dataset_id}/{SERIES_ID}/svcomp{year[2:]}__{tool}__{ts}.u64"
        expected_paths.add(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"missing index row {rel}")
        payload = struct.pack(f"<{len(vals)}Q", *vals)
        disk = open(os.path.join(data_root, rel), "rb").read()
        if disk != payload:
            fail(f"sample bytes differ from re-derivation: {rel}")
        checks = {
            "dataset_id": dataset_id, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 64,
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(payload),
            "value_count": len(vals), "competition_year": int(year), "tool": tool, "execution_timestamp": ts,
            "memlimit": MEMLIMIT, "run_definitions": rds, "source_files": kept_files,
            "source_file_count": len(kept_files),
            "runs_in_source": runs, "runs_without_memory": nomem, "min": min(vals), "max": max(vals),
            "distinct": len(set(vals)), "values_above_u32": sum(1 for x in vals if x > 0xFFFFFFFF),
            "values_ge_14999000000": sum(1 for x in vals if x >= 14_999_000_000),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        for k, want in checks.items():
            if row.get(k) != want:
                fail(f"{rel}: index field {k}={row.get(k)!r} expected {want!r}")
        if len(vals) >= 10 and len(set(vals)) == 1:
            fail(f"constant sample {rel}")
        total_bytes += len(payload)
        total_values += len(vals)

    if set(by_path) != expected_paths:
        fail(f"index rows without re-derived sample: {sorted(set(by_path) - expected_paths)[:3]}")
    on_disk = set()
    sroot = os.path.join(data_root, "samples", dataset_id)
    for dp, _, fs in os.walk(sroot):
        for f in fs:
            on_disk.add(os.path.relpath(os.path.join(dp, f), data_root))
    if on_disk != expected_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:3]}")

    counts = [r["value_count"] for r in idx]
    med = statistics.median(counts)
    if total_values < 10000 and total_bytes < 100_000:
        fail("below aggregate floor")
    if med < 1000:
        fail(f"median values per sample {med} < 1000")
    if total_bytes > 1_000_000_000:
        fail("primary bytes exceed 1e9")
    allmin = min(r["min"] for r in idx)
    allmax = max(r["max"] for r in idx)
    if allmin == allmax:
        fail("constant series")
    if sum(r["values_above_u32"] for r in idx) == 0:
        fail("no value above 2^32: not a genuine 64-bit stream")

    man = tomllib.load(open(manifest_path, "rb"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    if ser[0]["sample_count"] != len(idx) or ser[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
             f"!= realized {len(idx)}/{total_bytes}")
    stats = json.load(open(os.path.join(data_root, "filtered", dataset_id, "ingest_stats.json")))
    if stats["total_values"] != total_values or stats["runs_without_memory"] != nomem_all \
            or stats["files_dropped_memlimit"] != dropped:
        fail("ingest_stats totals disagree with re-derivation")
    print(f"verify ok samples={len(idx)} values={total_values} bytes={total_bytes} median_per_sample={med} "
          f"median_per_file={statistics.median(file_counts)} runs_without_memory={nomem_all} "
          f"files_dropped_memlimit={dropped} min={allmin} max={allmax}")


if __name__ == "__main__":
    main()
