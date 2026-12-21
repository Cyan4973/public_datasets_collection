#!/usr/bin/env python3
"""Westermo test system performance data set -> uint64 memory gauge samples.

Subcommands:
  checkfile  size + git blob SHA-1 (+ optional SHA-256) pin check of one file
  preflight  semantic check of one downloaded CSV (exact header, complete rows)
  build      emit one little-endian uint64 sample per server CSV for
             sys-mem-available and sys-mem-cache, plus the sample index

Pure standard library. The CSV is parsed by plain line splitting (the files
contain no quoting); verify_samples.py re-derives everything with the csv
module instead.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "westermo_testsys_node_mem_available_cache_bytes_u64"

HEADER_24 = (
    "timestamp,load-1m,load-5m,load-15m,sys-mem-swap-total,sys-mem-swap-free,"
    "sys-mem-free,sys-mem-cache,sys-mem-buffered,sys-mem-available,sys-mem-total,"
    "sys-fork-rate,sys-interrupt-rate,sys-context-switch-rate,sys-thermal,"
    "disk-io-time,disk-bytes-read,disk-bytes-written,disk-io-read,disk-io-write,"
    "cpu-iowait,cpu-system,cpu-user,server-up"
)
# systems 8, 11 and 17 have no sys-thermal column
HEADER_23 = HEADER_24.replace("sys-thermal,", "")
ALLOWED_HEADERS = (HEADER_24, HEADER_23)

# series_id -> source column
SERIES = (
    ("mem_available_bytes_u64", "sys-mem-available"),
    ("mem_cache_bytes_u64", "sys-mem-cache"),
)
PAGE = 4096
STEP = 30
MIN_VALUES = 1000
MIN_DISTINCT = 100
MIN_ROWS_PREFLIGHT = 80000
# sys-mem-total may change only across a timestamp gap (> 30 s since the previous
# kept row, i.e. a reboot) and by at most this many bytes (kernel reservation drift).
MAX_TOTAL_DELTA = 1 << 20

DIGITS = re.compile(r"[0-9]+\Z")


class Fatal(Exception):
    pass


def git_blob_sha1(path):
    size = os.path.getsize(path)
    h = hashlib.sha1(b"blob %d\0" % size)
    s256 = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
            s256.update(b)
    return h.hexdigest(), s256.hexdigest()


def cmd_checkfile(a):
    size = os.path.getsize(a.file)
    if size != a.size:
        print(f"PIN FAIL {a.file}: size {size} != {a.size}", file=sys.stderr)
        return 1
    blob, s256 = git_blob_sha1(a.file)
    if blob != a.git_blob_sha1:
        print(f"PIN FAIL {a.file}: git blob sha1 {blob} != {a.git_blob_sha1}", file=sys.stderr)
        return 1
    if a.sha256 and s256 != a.sha256:
        print(f"PIN FAIL {a.file}: sha256 {s256} != {a.sha256}", file=sys.stderr)
        return 1
    print(f"file_ok {os.path.basename(a.file)} bytes={size} git_blob_sha1={blob} sha256={s256}")
    return 0


def read_lines(path):
    with open(path, "rb") as f:
        raw = f.read()
    if not raw.endswith(b"\n"):
        raise Fatal(f"{path}: last line is not newline-terminated (truncated?)")
    text = raw.decode("ascii")
    lines = text.split("\n")
    assert lines[-1] == ""
    lines.pop()
    lines = [l[:-1] if l.endswith("\r") else l for l in lines]
    return lines


def cmd_preflight(a):
    lines = read_lines(a.file)
    header = lines[0]
    if header not in ALLOWED_HEADERS:
        raise Fatal(f"{a.file}: unexpected header {header!r}")
    ncol = header.count(",") + 1
    bad = sum(1 for l in lines[1:] if l.count(",") + 1 != ncol)
    if bad:
        raise Fatal(f"{a.file}: {bad} rows with wrong field count")
    if len(lines) - 1 < MIN_ROWS_PREFLIGHT:
        raise Fatal(f"{a.file}: only {len(lines) - 1} data rows")
    print(f"preflight_ok {os.path.basename(a.file)} columns={ncol} rows={len(lines) - 1}")
    return 0


def strict_uint(text, what):
    if not DIGITS.match(text):
        raise Fatal(f"non-integer value {text!r} in {what}")
    return int(text)


def extract(path):
    """Return (per-series value lists, stats) for one server CSV."""
    lines = read_lines(path)
    header = lines[0]
    if header not in ALLOWED_HEADERS:
        raise Fatal(f"{path}: unexpected header {header!r}")
    cols = header.split(",")
    ncol = len(cols)
    i_ts = cols.index("timestamp")
    i_up = cols.index("server-up")
    i_tot = cols.index("sys-mem-total")
    i_ser = [cols.index(c) for _, c in SERIES]

    values = [[] for _ in SERIES]
    empty = [0 for _ in SERIES]
    up_hist = {}
    rows_total = 0
    rows_down = 0
    prev_ts = None
    dups = gaps = irregular = 0
    max_step = 0
    ts_first = ts_last = None
    total = None
    total_first = None
    total_changes = []
    prev_kept_ts = None
    for ln, line in enumerate(lines[1:], start=2):
        f = line.split(",")
        if len(f) != ncol:
            raise Fatal(f"{path}:{ln}: {len(f)} fields, expected {ncol}")
        rows_total += 1
        ts = strict_uint(f[i_ts], f"{path}:{ln} timestamp")
        if prev_ts is not None:
            d = ts - prev_ts
            if d < 0:
                raise Fatal(f"{path}:{ln}: timestamp decreases {prev_ts} -> {ts}")
            if d == 0:
                dups += 1
            elif d != STEP:
                if d % STEP:
                    irregular += 1
                else:
                    gaps += 1
            max_step = max(max_step, d)
        prev_ts = ts
        up = f[i_up]
        up_hist[up] = up_hist.get(up, 0) + 1
        # README: server-up "values above 0 indicates that the server is available"
        try:
            up_val = float(up) if up != "" else 0.0
        except ValueError:
            raise Fatal(f"{path}:{ln}: unparseable server-up {up!r}")
        if not up_val > 0:
            rows_down += 1
            continue
        if ts_first is None:
            ts_first = ts
        ts_last = ts
        t = strict_uint(f[i_tot], f"{path}:{ln} sys-mem-total")
        if t % PAGE:
            raise Fatal(f"{path}:{ln}: sys-mem-total={t} not a multiple of {PAGE}")
        if total is None:
            total = total_first = t
        elif t != total:
            if not ts - prev_kept_ts > STEP:
                raise Fatal(f"{path}:{ln}: sys-mem-total changes {total} -> {t} without a timestamp gap")
            if abs(t - total) > MAX_TOTAL_DELTA:
                raise Fatal(f"{path}:{ln}: sys-mem-total jumps {total} -> {t} (> {MAX_TOTAL_DELTA} bytes)")
            total_changes.append([ts, total, t])
            total = t
        prev_kept_ts = ts
        for k, i in enumerate(i_ser):
            cell = f[i]
            if cell == "":
                empty[k] += 1
                continue
            v = strict_uint(cell, f"{path}:{ln} {cols[i]}")
            if v % PAGE:
                raise Fatal(f"{path}:{ln}: {cols[i]}={v} not a multiple of {PAGE}")
            if v > total:
                raise Fatal(f"{path}:{ln}: {cols[i]}={v} exceeds sys-mem-total={total}")
            values[k].append(v)
    if total is None:
        raise Fatal(f"{path}: no kept rows")
    stats = {
        "columns": ncol,
        "rows_total": rows_total,
        "rows_dropped_server_down": rows_down,
        "server_up_histogram": dict(sorted(up_hist.items())),
        "ts_first_kept": ts_first,
        "ts_last_kept": ts_last,
        "duplicate_timestamps": dups,
        "gaps_multiple_of_30s": gaps,
        "irregular_steps": irregular,
        "max_step_s": max_step,
        "mem_total_bytes": total_first,
        "mem_total_changes": total_changes,
        "empty_cells_dropped": {sid: empty[k] for k, (sid, _) in enumerate(SERIES)},
    }
    return values, stats


def degeneracy_check(vals, what):
    if len(vals) < MIN_VALUES:
        raise Fatal(f"{what}: only {len(vals)} values")
    nd = len(set(vals))
    if nd < MIN_DISTINCT:
        raise Fatal(f"{what}: only {nd} distinct values")
    return nd


def load_resources(path):
    out = []
    with open(path) as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if p[0] in ("system", ""):
                continue
            out.append((int(p[0]), p[1]))
    return out


def cmd_build(a):
    res = load_resources(a.resources)
    if [s for s, _ in res] != list(range(1, 20)):
        raise Fatal(f"resources.tsv must list systems 1..19, got {[s for s, _ in res]}")
    root = a.data_root
    samples_root = os.path.join(root, "samples", DATASET_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for sid, _ in SERIES:
        d = os.path.join(samples_root, sid)
        os.makedirs(d, exist_ok=True)
        for fn in os.listdir(d):
            if fn.endswith(".bin"):
                os.remove(os.path.join(d, fn))
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)

    index_rows = []
    ingest = {}
    for system, fname in res:
        path = os.path.join(a.downloads, fname)
        values, stats = extract(path)
        ingest[fname] = stats
        print(f"{fname}: rows={stats['rows_total']} down={stats['rows_dropped_server_down']} "
              f"dups={stats['duplicate_timestamps']} gaps={stats['gaps_multiple_of_30s']} "
              f"irregular={stats['irregular_steps']} total={stats['mem_total_bytes']} total_changes={stats['mem_total_changes']} "
              f"empty={stats['empty_cells_dropped']} up={stats['server_up_histogram']}")
        for k, (sid, col) in enumerate(SERIES):
            vals = values[k]
            nd = degeneracy_check(vals, f"{fname} {col}")
            blob = struct.pack(f"<{len(vals)}Q", *vals)
            rel = f"samples/{DATASET_ID}/{sid}/system-{system:02d}.bin"
            with open(os.path.join(root, rel), "wb") as f:
                f.write(blob)
            zero = sum(1 for x, y in zip(vals, vals[1:]) if x == y)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(blob),
                "value_count": len(vals),
                "source_file": f"data/{fname}",
                "source_column": col,
                "system": system,
                "rows_total": stats["rows_total"],
                "rows_dropped_server_down": stats["rows_dropped_server_down"],
                "empty_cells_dropped": stats["empty_cells_dropped"][sid],
                "duplicate_timestamps": stats["duplicate_timestamps"],
                "gaps_multiple_of_30s": stats["gaps_multiple_of_30s"],
                "irregular_steps": stats["irregular_steps"],
                "ts_first": stats["ts_first_kept"],
                "ts_last": stats["ts_last_kept"],
                "mem_total_bytes": stats["mem_total_bytes"],
                "mem_total_changes": stats["mem_total_changes"],
                "min": min(vals),
                "max": max(vals),
                "distinct_values": nd,
                "zero_delta_steps": zero,
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
            print(f"  {sid}: n={len(vals)} min={min(vals)} max={max(vals)} distinct={nd} "
                  f"zero_delta={zero / max(1, len(vals) - 1):.3f}")
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as f:
        json.dump(ingest, f, indent=1, sort_keys=True)
        f.write("\n")
    for sid, _ in SERIES:
        rs = [r for r in index_rows if r["series_id"] == sid]
        print(f"series {sid}: samples={len(rs)} bytes={sum(r['sample_size_bytes'] for r in rs)} "
              f"values={sum(r['value_count'] for r in rs)}")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("checkfile")
    c.add_argument("--file", required=True)
    c.add_argument("--size", type=int, required=True)
    c.add_argument("--git-blob-sha1", required=True)
    c.add_argument("--sha256", default="")
    c = sub.add_parser("preflight")
    c.add_argument("--file", required=True)
    c = sub.add_parser("build")
    c.add_argument("--resources", required=True)
    c.add_argument("--downloads", required=True)
    c.add_argument("--data-root", required=True)
    a = p.parse_args()
    try:
        return {"checkfile": cmd_checkfile, "preflight": cmd_preflight, "build": cmd_build}[a.cmd](a)
    except Fatal as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
