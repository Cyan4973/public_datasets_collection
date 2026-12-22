#!/usr/bin/env python3
"""Build SV-COMP per-run peak-memory samples (uint64 bytes, little-endian).

Usage: build_svcomp.py <resources.tsv> <results_dir> <data_root> <dataset_id>

One sample = one BenchExec benchmark execution = one verifier in one
competition year (one result-file timestamp prefix; every tool has exactly
one per year). Its run-set result files are concatenated in run-definition
order (first appearance in the published index), and within a run definition
in published task-set order, which reproduces BenchExec's own per-run-
definition results files. One value per <run>: the 'memory' column (peak
cgroup memory in bytes). Only local files are read.
"""
import array
import bz2
import csv
import hashlib
import json
import os
import re
import statistics
import sys
import xml.etree.ElementTree as ET

SERIES_ID = "peak_memory_bytes_u64"
MEMLIMIT = "15000000000B"
PAGE = 4096
MAX_PRIMARY_BYTES = 1_000_000_000
NAME_RE = re.compile(
    r"^(?P<tool>[A-Za-z0-9_+-][A-Za-z0-9_.+-]*?)\.(?P<ts>\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.results\."
    r"(?P<rundef>[^.]+)\.(?P<taskset>.+?)\.xml\.bz2(?:\.(?:fixed|merged)\.xml\.bz2)?$"
)
MEM_RE = re.compile(r"^(\d+)B$")


def load_resources(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8"), delimiter="\t"))
    if not rows:
        raise SystemExit("FATAL: empty resources.tsv")
    return rows


def group_resources(rows):
    """Return ordered list of (key, [(rundef, [row, ...]), ...])."""
    groups = {}
    for r in rows:
        m = NAME_RE.match(r["name"])
        if not m:
            raise SystemExit(f"FATAL: unparseable name {r['name']!r}")
        d = m.groupdict()
        r = dict(r, **d, seq_i=int(r["seq"]))
        key = (r["year"], d["tool"], d["ts"])
        groups.setdefault(key, []).append(r)
    tools_per_year = {}
    for (year, tool, ts) in groups:
        tools_per_year.setdefault((year, tool), set()).add(ts)
    multi = {k: v for k, v in tools_per_year.items() if len(v) > 1}
    if multi:
        raise SystemExit(f"FATAL: tools with more than one execution timestamp in a year: {sorted(multi)[:5]}")
    out = []
    for key, rs in groups.items():
        first = {}
        for r in rs:
            first[r["rundef"]] = min(first.get(r["rundef"], 1 << 30), r["seq_i"])
        rundefs = sorted(first, key=lambda k: first[k])
        parts = [(rd, sorted((r for r in rs if r["rundef"] == rd), key=lambda r: r["seq_i"])) for rd in rundefs]
        out.append((key, min(r["seq_i"] for r in rs), parts))
    out.sort(key=lambda g: (g[0][0], g[1]))
    return [(k, p) for k, _, p in out]


def parse_file(path, row, stats):
    blob = open(path, "rb").read()
    if len(blob) != int(row["size_bytes"]):
        raise SystemExit(f"FATAL: size mismatch {path}")
    if row.get("sha256") not in (None, "", "-") and hashlib.sha256(blob).hexdigest() != row["sha256"]:
        raise SystemExit(f"FATAL: sha256 mismatch {path}")
    root = ET.fromstring(bz2.decompress(blob))
    if root.tag != "result":
        raise SystemExit(f"FATAL: {row['name']}: root <{root.tag}> is not <result>")
    if root.get("name") != f"{row['rundef']}.{row['taskset']}":
        raise SystemExit(f"FATAL: {row['name']}: result name {root.get('name')!r} does not match file name")
    if root.get("benchmarkname") != row["tool"]:
        raise SystemExit(f"FATAL: {row['name']}: benchmarkname {root.get('benchmarkname')!r} != {row['tool']!r}")
    date = root.get("date", "")
    if date[:19].replace(" ", "_").replace(":", "-") != row["ts"]:
        raise SystemExit(f"FATAL: {row['name']}: result date {date!r} does not match timestamp {row['ts']}")
    header = {k: root.get(k) for k in ("tool", "version", "generator", "memlimit", "timelimit", "cpuCores", "date")}
    if root.get("memlimit") != MEMLIMIT:
        stats["files_dropped_memlimit"] += 1
        stats["dropped_files"].append(row["name"])
        return None, header, 0, 0
    runs = root.findall("run")
    if len(runs) != sum(1 for _ in root.iter("run")):
        raise SystemExit(f"FATAL: {row['name']}: nested <run> elements")
    if not runs:
        raise SystemExit(f"FATAL: {row['name']}: no <run> elements")
    vals = []
    nomem = 0
    for run in runs:
        mem = [c.get("value") for c in run.findall("column") if c.get("title") == "memory"]
        if not mem:
            nomem += 1
            continue
        if len(mem) > 1:
            raise SystemExit(f"FATAL: {row['name']}: run {run.get('name')} has {len(mem)} memory columns")
        m = MEM_RE.match(mem[0] or "")
        if not m:
            raise SystemExit(f"FATAL: {row['name']}: unparseable memory value {mem[0]!r}")
        v = int(m.group(1))
        if v <= 0 or v >= 1 << 64:
            raise SystemExit(f"FATAL: {row['name']}: memory value {v} out of range")
        if v % PAGE:
            raise SystemExit(f"FATAL: {row['name']}: memory value {v} is not a multiple of {PAGE}")
        vals.append(v)
    return vals, header, len(runs), nomem


def main():
    res_path, results_dir, data_root, dataset_id = sys.argv[1:5]
    samples_root = os.path.join(data_root, "samples", dataset_id)
    series_dir = os.path.join(samples_root, SERIES_ID)
    index_dir = os.path.join(data_root, "index", dataset_id)
    filtered_dir = os.path.join(data_root, "filtered", dataset_id)
    for d in (series_dir, index_dir, filtered_dir):
        os.makedirs(d, exist_ok=True)
    for dp, _, fs in os.walk(samples_root):
        for f in fs:
            os.remove(os.path.join(dp, f))

    rows = load_resources(res_path)
    groups = group_resources(rows)
    stats = {"files_dropped_memlimit": 0, "dropped_files": [], "runs_total": 0, "runs_without_memory": 0,
             "executions_dropped_empty": 0}
    file_value_counts = []
    rundef_value_counts = []
    index_rows = []
    total_bytes = 0
    total_values = 0
    for (year, tool, ts), parts in groups:
        values = array.array("Q")
        if values.itemsize != 8:
            raise SystemExit("FATAL: array('Q') is not 8 bytes")
        runs_total = nomem_total = 0
        headers = []
        rd_names = []
        files = []
        for rd, rs in parts:
            rd_count = 0
            for r in rs:
                vals, header, nruns, nomem = parse_file(os.path.join(results_dir, year, r["name"]), r, stats)
                headers.append(header)
                if vals is None:
                    continue
                values.extend(vals)
                file_value_counts.append(len(vals))
                rd_count += len(vals)
                runs_total += nruns
                nomem_total += nomem
                files.append(r["name"])
            if rd_count:
                rundef_value_counts.append(rd_count)
                rd_names.append(rd)
        stats["runs_total"] += runs_total
        stats["runs_without_memory"] += nomem_total
        if len(values) == 0:
            stats["executions_dropped_empty"] += 1
            continue
        if sys.byteorder != "little":
            values.byteswap()
        payload = values.tobytes()
        if sys.byteorder != "little":
            values.byteswap()
        fname = f"svcomp{year[2:]}__{tool}__{ts}.u64"
        rel = os.path.join("samples", dataset_id, SERIES_ID, fname)
        with open(os.path.join(data_root, rel), "wb") as fh:
            fh.write(payload)
        vs = list(values)
        h0 = headers[0]
        index_rows.append({
            "dataset_id": dataset_id,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(vs),
            "competition": f"SV-COMP {year}",
            "competition_year": int(year),
            "tool": tool,
            "execution_timestamp": ts,
            "benchexec_date": h0["date"],
            "tool_display_name": h0["tool"],
            "tool_version": h0["version"],
            "benchexec_generator": h0["generator"],
            "cpu_cores": h0["cpuCores"],
            "memlimit": MEMLIMIT,
            "timelimit": h0["timelimit"],
            "run_definitions": rd_names,
            "source_files": files,
            "source_file_count": len(files),
            "runs_in_source": runs_total,
            "runs_without_memory": nomem_total,
            "min": min(vs),
            "max": max(vs),
            "distinct": len(set(vs)),
            "values_above_u32": sum(1 for v in vs if v > 0xFFFFFFFF),
            "values_ge_14999000000": sum(1 for v in vs if v >= 14_999_000_000),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        total_bytes += len(payload)
        total_values += len(vs)
        print(f"sample {fname} files={len(files)} rundefs={len(rd_names)} values={len(vs)} nomem={nomem_total} "
              f"min={min(vs)} max={max(vs)}")

    if not index_rows:
        raise SystemExit("FATAL: no samples")
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"FATAL: primary bytes {total_bytes} exceed {MAX_PRIMARY_BYTES}")
    exec_counts = [r["value_count"] for r in index_rows]
    med_exec = statistics.median(exec_counts)
    med_file = statistics.median(file_value_counts)
    med_rd = statistics.median(rundef_value_counts)
    for r in index_rows:
        if r["value_count"] >= 10 and r["distinct"] == 1:
            raise SystemExit(f"FATAL: constant sample {r['sample_path']}")
    if med_exec < 1000:
        raise SystemExit(f"FATAL: per-execution median {med_exec} < 1000")
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    per_year = {}
    for r in index_rows:
        y = per_year.setdefault(str(r["competition_year"]), {"samples": 0, "values": 0})
        y["samples"] += 1
        y["values"] += r["value_count"]
    summary = {
        "dataset_id": dataset_id,
        "series_id": SERIES_ID,
        "source_files": len(rows),
        "executions": len(groups),
        "samples": len(index_rows),
        "total_values": total_values,
        "total_bytes": total_bytes,
        "median_values_per_execution_sample": med_exec,
        "median_values_per_run_definition": med_rd,
        "median_values_per_result_file": med_file,
        "run_definitions": len(rundef_value_counts),
        "per_year": per_year,
        **stats,
    }
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "dropped_files"}, sort_keys=True))


if __name__ == "__main__":
    main()
