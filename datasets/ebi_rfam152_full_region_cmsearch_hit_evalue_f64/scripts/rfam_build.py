#!/usr/bin/env python3
"""Build one float64 E-value sample per large Rfam 15.2 family.

Streams Rfam.full_region.gz (no extraction), keeps the evalue_score column
of every row of a family in published row order, and writes one raw
little-endian IEEE-754 binary64 file per family having at least MIN_HITS
rows. Pure standard library.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
import shutil
import sys
from array import array
from pathlib import Path

DATASET_ID = "ebi_rfam152_full_region_cmsearch_hit_evalue_f64"
SERIES_ID = DATASET_ID
MIN_HITS = 1000
HEADER = [
    "rfam_acc", "rfamseq_acc", "seq_start", "seq_end", "bit_score",
    "evalue_score", "cm_start", "cm_end", "truncated", "type",
]
ACC_RE = re.compile(r"RF\d{5}\Z")
EVALUE_RE = re.compile(r"[0-9]+(\.[0-9]*)?([eE][+-]?[0-9]+)?\Z")
NONZERO_DIGIT_RE = re.compile(r"[1-9]")
TRUNCATED = {"0", "3", "5", "53"}
TYPES = {"full", "seed"}
DBL_MIN_NORMAL = 2.2250738585072014e-308
FLT_MIN_NORMAL = 1.1754943508222875e-38
WATCH = ["RF00177", "RF02541", "RF02543", "RF01960", "RF00028", "RF00005", "RF00001"]


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def load_family_table(path: Path) -> dict[str, int]:
    num_full: dict[str, int] = {}
    with gzip.open(path, "rt", encoding="utf-8", errors="strict", newline="\n") as fh:
        for line_no, line in enumerate(fh, 1):
            line = line.rstrip("\n")
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) != 35:
                fail(f"family.txt line {line_no}: {len(parts)} fields, expected 35")
            acc = parts[0]
            if not ACC_RE.match(acc) or acc in num_full:
                fail(f"family.txt line {line_no}: bad or duplicate accession {acc!r}")
            if not parts[15].isdigit():
                fail(f"family.txt line {line_no}: num_full {parts[15]!r} is not an integer")
            num_full[acc] = int(parts[15])
    return num_full


def parse_evalue(token: str, where: str) -> float:
    if not EVALUE_RE.match(token):
        fail(f"{where}: unparsable evalue_score {token!r}")
    value = float(token)
    if not math.isfinite(value):
        fail(f"{where}: non-finite evalue_score {token!r}")
    if value == 0.0 and NONZERO_DIGIT_RE.search(token.split("e")[0].split("E")[0]):
        fail(f"{where}: evalue_score {token!r} underflows binary64")
    return value


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--full-region", type=Path, required=True)
    ap.add_argument("--family", type=Path, required=True)
    ap.add_argument("--samples-dir", type=Path, required=True)
    ap.add_argument("--index", type=Path, required=True)
    ap.add_argument("--stats", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()

    num_full = load_family_table(args.family)
    print(f"family_table families={len(num_full)} sum_num_full={sum(num_full.values())}")

    series_dir = args.samples_dir / SERIES_ID
    if args.samples_dir.exists():
        shutil.rmtree(args.samples_dir)
    series_dir.mkdir(parents=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    data_root = args.data_root.resolve()

    src_sha = hashlib.sha256()
    with args.full_region.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            src_sha.update(chunk)

    seen: set[str] = set()
    fam_rows: dict[str, tuple[int, int]] = {}  # acc -> (full, seed)
    index_rows: list[dict] = []
    agg = hashlib.sha256()
    g = {
        "rows": 0, "full": 0, "seed": 0, "printed_zero": 0, "subnormal_f64": 0,
        "below_f32_min_normal": 0, "kept_rows": 0, "kept_printed_zero": 0,
        "kept_subnormal_f64": 0, "kept_below_f32_min_normal": 0,
    }
    global_min_pos = (math.inf, "")
    global_max = (-math.inf, "")
    watch: dict[str, dict] = {}

    cur = None
    vals = array("d")
    n_full = n_seed = n_zero = n_sub = n_f32 = 0
    min_pos = (math.inf, "")
    vmax = (-math.inf, "")

    def flush() -> None:
        nonlocal vals, global_min_pos, global_max
        acc = cur
        total = len(vals)
        fam_rows[acc] = (n_full, n_seed)
        g["printed_zero"] += n_zero
        g["subnormal_f64"] += n_sub
        g["below_f32_min_normal"] += n_f32
        if min_pos[0] < global_min_pos[0]:
            global_min_pos = min_pos
        if vmax[0] > global_max[0]:
            global_max = vmax
        if acc in WATCH:
            watch[acc] = {
                "rows": total, "min_positive": min_pos[1], "max": vmax[1],
                "printed_zero": n_zero, "subnormal_f64": n_sub,
                "below_f32_min_normal": n_f32,
            }
        if total >= MIN_HITS:
            if min(vals) == max(vals):
                fail(f"family {acc}: constant evalue sample")
            out = vals
            if sys.byteorder != "little":
                out = array("d", vals)
                out.byteswap()
            data = out.tobytes()
            path = series_dir / f"{acc}.bin"
            path.write_bytes(data)
            agg.update(data)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_id": acc,
                "rfam_acc": acc,
                "sample_path": str(path.resolve().relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(data),
                "value_count": total,
                "full_rows": n_full,
                "seed_rows": n_seed,
                "min": min(vals),
                "max": max(vals),
                "sha256": hashlib.sha256(data).hexdigest(),
            })
            g["kept_rows"] += total
            g["kept_printed_zero"] += n_zero
            g["kept_subnormal_f64"] += n_sub
            g["kept_below_f32_min_normal"] += n_f32
        vals = array("d")

    with gzip.open(args.full_region, "rt", encoding="ascii", errors="strict", newline="\n") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != HEADER:
            fail(f"unexpected header {header}")
        for line_no, line in enumerate(fh, 2):
            if not line.endswith("\n"):
                fail(f"line {line_no}: missing newline (truncated file?)")
            parts = line[:-1].split("\t")
            if len(parts) != 10:
                fail(f"line {line_no}: {len(parts)} fields, expected 10")
            acc = parts[0]
            if acc != cur:
                if cur is not None:
                    flush()
                if not ACC_RE.match(acc):
                    fail(f"line {line_no}: bad rfam_acc {acc!r}")
                if acc in seen:
                    fail(f"line {line_no}: family {acc} reappears after other families (non-contiguous)")
                if acc not in num_full:
                    fail(f"line {line_no}: family {acc} absent from family.txt")
                seen.add(acc)
                cur = acc
                n_full = n_seed = n_zero = n_sub = n_f32 = 0
                min_pos = (math.inf, "")
                vmax = (-math.inf, "")
            rtype = parts[9]
            if rtype == "full":
                n_full += 1
            elif rtype == "seed":
                n_seed += 1
            else:
                fail(f"line {line_no}: unexpected type {rtype!r}")
            if parts[8] not in TRUNCATED:
                fail(f"line {line_no}: unexpected truncated {parts[8]!r}")
            token = parts[5]
            v = parse_evalue(token, f"line {line_no}")
            vals.append(v)
            if v == 0.0:
                n_zero += 1
            else:
                if v < min_pos[0]:
                    min_pos = (v, token)
                if v < DBL_MIN_NORMAL:
                    n_sub += 1
                if v < FLT_MIN_NORMAL:
                    n_f32 += 1
            if v > vmax[0]:
                vmax = (v, token)
    if cur is None:
        fail("no data rows")
    flush()

    for acc, (nf, ns) in fam_rows.items():
        g["full"] += nf
        g["seed"] += ns
        g["rows"] += nf + ns
    for acc, nf in num_full.items():
        rows = fam_rows.get(acc, (0, 0))[0]
        if rows != nf:
            fail(f"family {acc}: {rows} full-type rows in Rfam.full_region but family.txt num_full={nf}")
    selected_by_rows = sorted(r["rfam_acc"] for r in index_rows)
    selected_by_num_full = sorted(a for a, n in num_full.items() if n >= MIN_HITS)
    values = [r["value_count"] for r in index_rows]
    values_sorted = sorted(values)
    median = values_sorted[len(values_sorted) // 2] if len(values_sorted) % 2 else (
        (values_sorted[len(values_sorted) // 2 - 1] + values_sorted[len(values_sorted) // 2]) / 2)

    with args.index.open("w", encoding="utf-8") as out:
        for row in index_rows:
            out.write(json.dumps(row, sort_keys=True) + "\n")

    stats = {
        "dataset_id": DATASET_ID,
        "source_sha256": src_sha.hexdigest(),
        "min_hits": MIN_HITS,
        "families_in_file": len(fam_rows),
        "families_in_family_table": len(num_full),
        "rows_in_file": g["rows"],
        "full_rows_in_file": g["full"],
        "seed_rows_in_file": g["seed"],
        "printed_zero_in_file": g["printed_zero"],
        "subnormal_f64_in_file": g["subnormal_f64"],
        "below_f32_min_normal_in_file": g["below_f32_min_normal"],
        "sample_count": len(index_rows),
        "kept_values": g["kept_rows"],
        "total_size_bytes": 8 * g["kept_rows"],
        "median_values_per_sample": median,
        "kept_printed_zero": g["kept_printed_zero"],
        "kept_subnormal_f64": g["kept_subnormal_f64"],
        "kept_below_f32_min_normal": g["kept_below_f32_min_normal"],
        "global_min_positive_token": global_min_pos[1],
        "global_max_token": global_max[1],
        "kept_min": min(r["min"] for r in index_rows),
        "kept_max": max(r["max"] for r in index_rows),
        "selected_by_rows_not_num_full": sorted(set(selected_by_rows) - set(selected_by_num_full)),
        "selected_by_num_full_not_rows": sorted(set(selected_by_num_full) - set(selected_by_rows)),
        "watch_families": watch,
        "aggregate_sha256": agg.hexdigest(),
    }
    args.stats.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for k, v in stats.items():
        if k != "watch_families":
            print(f"{k}={v}")
    for acc, w in sorted(watch.items()):
        print(f"watch {acc} {json.dumps(w, sort_keys=True)}")


if __name__ == "__main__":
    main()
