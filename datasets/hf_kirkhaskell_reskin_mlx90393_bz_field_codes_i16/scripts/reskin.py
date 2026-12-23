#!/usr/bin/env python3
"""Download validation and build for hf_kirkhaskell_reskin_mlx90393_bz_field_codes_i16.

Pure standard library. Network I/O is done by download.sh with curl; this
script only inspects local files.

Subcommands
  check-tree     the paged HF tree listing at the pinned revision must match
                 scripts/runs.tsv (sizes, LFS sha256 / git blob sha1) for all 60 runs
  check-file     size + hash (lfs_sha256 or git_blob_sha1) of one local file
  check-csv      semantic check of a downloaded samples.csv (header, lattice of
                 the first rows, complete final line)
  check-session  session.json of a run: identity (skin, sheet) and no gain override
  build          emit one int16 sample per included run (sensor-major Bz codes)
"""
import argparse
import array
import csv
import glob
import hashlib
import json
import math
import os
import re
import sys

DATASET_ID = "hf_kirkhaskell_reskin_mlx90393_bz_field_codes_i16"
SERIES_ID = "run_mlx90393_bz_codes_i16"
SENSORS = ("ctr", "rgt", "lft", "far", "near")
Z_COLS = tuple(f"Z_{s}_mT" for s in SENSORS)
LSB_MT = 0.00242          # MLX90393 Z axis, GAIN_SEL 0 (5x), RES 1: 2.42 uT/LSB
LATTICE_TOL_MT = 6e-5      # 4-decimal text rounding (<= 4e-5) plus margin; half-step is 1.21e-3
NUM_RE = re.compile(r"^-?[0-9]+(\.[0-9]{1,4})?$")
MIN_ROWS = 1000
MIN_MEDIAN_ABS_CODE = 1000  # every sensor must sit under a magnet (|rest Bz| ~ 4-7 mT)
MIN_RETAINED = 40
EXPECTED_RUNS_TOTAL = 60


def read_runs(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            p = line.rstrip("\n").split("\t")
            if len(p) != 9:
                raise SystemExit(f"FATAL: malformed runs.tsv line: {line!r}")
            rows.append({
                "run_id": p[0], "skin": p[1], "sheet": p[2], "status": p[3],
                "csv_bytes": int(p[4]), "csv_hash_kind": p[5], "csv_hash": p[6],
                "session_bytes": int(p[7]), "session_sha1": p[8],
            })
    return rows


def file_hash(path, kind):
    size = os.path.getsize(path)
    if kind == "lfs_sha256":
        h = hashlib.sha256()
    elif kind == "git_blob_sha1":
        h = hashlib.sha1()
        h.update(b"blob %d\0" % size)
    elif kind == "sha256":
        h = hashlib.sha256()
    else:
        raise SystemExit(f"FATAL: unknown hash kind {kind}")
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_check_tree(a):
    entries = []
    pages = sorted(glob.glob(os.path.join(a.tree_dir, "tree_page_*.json")))
    if not pages:
        raise SystemExit("FATAL: no tree pages")
    for p in pages:
        data = json.load(open(p, encoding="utf-8"))
        if not isinstance(data, list):
            raise SystemExit(f"FATAL: tree page {p} is not a JSON list")
        entries.extend(data)
    tree = {e["path"]: e for e in entries}
    runs = read_runs(a.runs)
    csvs = sorted(p for p in tree if p.endswith("/samples.csv"))
    if len(runs) != EXPECTED_RUNS_TOTAL or len(csvs) != EXPECTED_RUNS_TOTAL:
        raise SystemExit(f"FATAL: expected {EXPECTED_RUNS_TOTAL} runs, runs.tsv={len(runs)} tree={len(csvs)}")
    for r in runs:
        e = tree.get(f"collect/{r['run_id']}/samples.csv")
        if e is None or e.get("size") != r["csv_bytes"]:
            raise SystemExit(f"FATAL: tree samples.csv size differs for {r['run_id']}")
        if r["csv_hash_kind"] == "lfs_sha256":
            ok = (e.get("lfs") or {}).get("oid") == r["csv_hash"]
        else:
            ok = not e.get("lfs") and e.get("oid") == r["csv_hash"]
        if not ok:
            raise SystemExit(f"FATAL: tree samples.csv hash differs for {r['run_id']}")
        s = tree.get(f"collect/{r['run_id']}/session.json")
        if s is None or s.get("size") != r["session_bytes"] or s.get("oid") != r["session_sha1"] or s.get("lfs"):
            raise SystemExit(f"FATAL: tree session.json differs for {r['run_id']}")
    n_inc = sum(r["status"] == "included" for r in runs)
    print(f"tree_validation=ok runs={len(runs)} included={n_inc} entries={len(entries)}")


def cmd_check_file(a):
    size = os.path.getsize(a.path)
    if size != a.size:
        print(f"size mismatch {a.path}: {size} != {a.size}", file=sys.stderr)
        sys.exit(3)
    got = file_hash(a.path, a.kind)
    if got != a.hash:
        print(f"hash mismatch {a.path}: {a.kind} {got} != {a.hash}", file=sys.stderr)
        sys.exit(3)


def cmd_check_csv(a):
    with open(a.path, "rb") as f:
        f.seek(max(0, os.path.getsize(a.path) - 2))
        tail = f.read()
    if not tail.endswith(b"\n"):
        print("samples.csv does not end with a newline (truncated?)", file=sys.stderr)
        sys.exit(3)
    with open(a.path, newline="", encoding="utf-8") as f:
        rd = csv.DictReader(f)
        missing = [c for c in Z_COLS + ("t_s", "sat") if c not in (rd.fieldnames or [])]
        if missing:
            print(f"samples.csv header lacks {missing}", file=sys.stderr)
            sys.exit(3)
        n = 0
        for row in rd:
            for c in Z_COLS:
                s = row[c]
                if s is None or not NUM_RE.match(s):
                    print(f"bad {c} cell {s!r} in data row {n + 1}", file=sys.stderr)
                    sys.exit(3)
                v = float(s)
                if abs(v - round(v / LSB_MT) * LSB_MT) > LATTICE_TOL_MT:
                    print(f"{c} value {s} off the 2.42 uT lattice in data row {n + 1}", file=sys.stderr)
                    sys.exit(3)
            n += 1
            if n >= 200:
                break
    if n < 200:
        print(f"samples.csv has only {n} data rows", file=sys.stderr)
        sys.exit(3)


def check_session(path, run):
    d = json.load(open(path, encoding="utf-8"))
    skin = d.get("skin") or "-"
    if skin != run["skin"] or d.get("sheet") != run["sheet"]:
        raise ValueError(f"session.json identity {skin!r}/{d.get('sheet')!r} != runs.tsv {run['skin']!r}/{run['sheet']!r}")
    if "field_scale" in d and d["field_scale"] != 1:
        raise ValueError(f"session.json declares field_scale {d['field_scale']!r} (chip gain override)")
    return d


def cmd_check_session(a):
    run = {"skin": a.skin, "sheet": a.sheet}
    try:
        check_session(a.path, run)
    except (ValueError, json.JSONDecodeError) as e:
        print(str(e), file=sys.stderr)
        sys.exit(3)


class RunRejected(Exception):
    pass


def decode_run(csv_path):
    """Return (per-sensor int16 arrays, rows, sat_rows) or raise RunRejected."""
    cols = [array.array("h") for _ in SENSORS]
    rows = 0
    sat_rows = 0
    with open(csv_path, "rb") as f:
        f.seek(max(0, os.path.getsize(csv_path) - 1))
        if f.read() != b"\n":
            raise RunRejected("file does not end with a newline (truncated final row)")
    with open(csv_path, newline="", encoding="utf-8") as f:
        rd = csv.DictReader(f)
        fields = rd.fieldnames or []
        for c in Z_COLS + ("sat",):
            if c not in fields:
                raise RunRejected(f"header lacks {c}")
        for row in rd:
            if None in row:
                raise RunRejected(f"data row {rows + 1} has extra fields")
            if any(v is None for v in row.values()):
                raise RunRejected(f"data row {rows + 1} has missing fields")
            if rd.line_num != rows + 2:  # DictReader silently skips blank lines; treat them as malformed
                raise RunRejected(f"blank or multi-line record before data row {rows + 1}")
            for k, c in enumerate(Z_COLS):
                s = row[c]
                if s is None or not NUM_RE.match(s):
                    raise RunRejected(f"data row {rows + 1}: {c} cell {s!r} is empty or non-numeric")
                v = float(s)
                if not math.isfinite(v):
                    raise RunRejected(f"data row {rows + 1}: {c} not finite")
                code = round(v / LSB_MT)
                if abs(v - code * LSB_MT) > LATTICE_TOL_MT:
                    raise RunRejected(f"data row {rows + 1}: {c}={s} off the 2.42 uT lattice")
                if not -32768 <= code <= 32767:
                    raise RunRejected(f"data row {rows + 1}: {c} code {code} outside int16")
                cols[k].append(code)
            sat = row["sat"]
            if sat not in ("0", "1"):
                raise RunRejected(f"data row {rows + 1}: sat {sat!r} not 0/1")
            sat_rows += sat == "1"
            rows += 1
    if rows < MIN_ROWS:
        raise RunRejected(f"only {rows} rows (< {MIN_ROWS})")
    for s, col in zip(SENSORS, cols):
        srt = sorted(abs(x) for x in col)
        med = srt[len(srt) // 2]
        if med < MIN_MEDIAN_ABS_CODE:
            raise RunRejected(f"sensor {s} median |code| {med} < {MIN_MEDIAN_ABS_CODE} (no magnet over it)")
        if min(col) == max(col):
            raise RunRejected(f"sensor {s} stream is constant")
    return cols, rows, sat_rows


def cmd_build(a):
    runs = read_runs(a.runs)
    out_dir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    for old in glob.glob(os.path.join(out_dir, "*.bin")):
        os.remove(old)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    index_rows, rejected, excluded = [], [], []
    seen_sha = {}
    for run in runs:
        rid = run["run_id"]
        if run["status"] != "included":
            excluded.append({"run_id": rid, "skin": run["skin"], "reason": run["status"]})
            continue
        run_dir = os.path.join(a.download_dir, "collect", rid)
        csv_path = os.path.join(run_dir, "samples.csv")
        sess_path = os.path.join(run_dir, "session.json")
        if not os.path.isfile(csv_path) or os.path.getsize(csv_path) != run["csv_bytes"]:
            raise SystemExit(f"FATAL: missing or wrong-size {csv_path}; run download.sh")
        if not os.path.isfile(sess_path) or os.path.getsize(sess_path) != run["session_bytes"]:
            raise SystemExit(f"FATAL: missing or wrong-size {sess_path}; run download.sh")
        try:
            check_session(sess_path, run)
        except ValueError as e:
            raise SystemExit(f"FATAL: {rid}: {e}")
        try:
            cols, nrows, sat_rows = decode_run(csv_path)
        except RunRejected as e:
            print(f"REJECT run={rid}: {e}")
            rejected.append({"run_id": rid, "skin": run["skin"], "reason": str(e)})
            continue
        payload = array.array("h")
        for col in cols:
            payload.extend(col)
        if sys.byteorder != "little":
            payload.byteswap()
        data = payload.tobytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha in seen_sha:
            print(f"REJECT run={rid}: exact duplicate of {seen_sha[sha]}")
            rejected.append({"run_id": rid, "skin": run["skin"], "reason": f"duplicate of {seen_sha[sha]}"})
            continue
        seen_sha[sha] = rid
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{rid}.bin"
        with open(os.path.join(a.data_root, rel), "wb") as f:
            f.write(data)
        per = {}
        for s, col in zip(SENSORS, cols):
            per[s] = {"min": min(col), "max": max(col)}
        allv = [v for col in cols for v in col]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": len(payload),
            "run_id": rid,
            "skin": run["skin"],
            "sheet": run["sheet"],
            "rows": nrows,
            "shape": [len(SENSORS), nrows],
            "sensor_order": list(SENSORS),
            "sensor_value_offsets": [k * nrows for k in range(len(SENSORS) + 1)],
            "per_sensor_min_max": per,
            "min": min(allv),
            "max": max(allv),
            "sat_rows": sat_rows,
            "lsb_uT": 2.42,
            "source_path": f"collect/{rid}/samples.csv",
            "source_bytes": run["csv_bytes"],
            "source_hash": f"{run['csv_hash_kind']}:{run['csv_hash']}",
            "sha256": sha,
        })
        print(f"run={rid} skin={run['skin']} rows={nrows} values={len(payload)} sat_rows={sat_rows} "
              f"min={min(allv)} max={max(allv)}")
    if len(index_rows) < MIN_RETAINED:
        raise SystemExit(f"FATAL: only {len(index_rows)} runs retained (< {MIN_RETAINED})")
    with open(a.index + ".tmp", "w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "runs_total": len(runs),
        "runs_included_by_policy": sum(r["status"] == "included" for r in runs),
        "runs_retained": len(index_rows),
        "runs_rejected": rejected,
        "runs_excluded_by_policy": excluded,
        "sample_count": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_rows": sum(r["rows"] for r in index_rows),
        "sat_rows": sum(r["sat_rows"] for r in index_rows),
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "median_value_count": sorted(r["value_count"] for r in index_rows)[len(index_rows) // 2],
    }
    with open(a.stats, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
        f.write("\n")
    print("SUMMARY " + json.dumps({k: v for k, v in stats.items() if not isinstance(v, list)}, sort_keys=True))
    print(f"rejected={len(rejected)} excluded_by_policy={len(excluded)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-tree")
    p.add_argument("--tree-dir", required=True)
    p.add_argument("--runs", required=True)
    p = sub.add_parser("check-file")
    p.add_argument("--path", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--kind", required=True)
    p.add_argument("--hash", required=True)
    p = sub.add_parser("check-csv")
    p.add_argument("--path", required=True)
    p = sub.add_parser("check-session")
    p.add_argument("--path", required=True)
    p.add_argument("--skin", required=True)
    p.add_argument("--sheet", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--runs", required=True)
    a = ap.parse_args()
    {"check-tree": cmd_check_tree, "check-file": cmd_check_file, "check-csv": cmd_check_csv,
     "check-session": cmd_check_session, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
