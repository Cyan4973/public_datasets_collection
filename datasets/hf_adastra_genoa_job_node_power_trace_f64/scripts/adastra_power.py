"""Plan, check and build the Adastra GENOA single-node job power traces (pure stdlib, no network).

Source: Zenodo-ML/Adastra-MI250-GENOA-90days-Telemetry (HF mirror of Zenodo 10.5281/zenodo.21834931,
Cirou 2026, CC BY 4.0), file AdastaJobsMix_90days.parquet at a pinned revision. One parquet row is
one Slurm job; node_power_consumption is an OPTIONAL LIST<OPTIONAL DOUBLE> (watts, one value per
20 s step).

Subcommands (all paths are local):
  footer-len TAIL8                      -> FileMetaData length
  plan-small FOOTER SIZE                -> TSV rg, column, start, length of the selector chunks
                                           (partition, num_nodes_alloc, job_id) of all 40 row groups
  plan-power FOOTER SIZE DLDIR          -> TSV of node_power_consumption chunks for the row groups
                                           whose DECODED partition column contains 'genoa'
  check DLDIR SIZE                      -> decode every fetched chunk and print the selection summary
  build DATA_ROOT                       -> samples/<id>/node_power_w_f64/job<job_id>.bin + index + stats

Selection (identical in build and verify_power.py):
  partition == b'genoa' AND num_nodes_alloc == 1 AND the node_power_consumption list is non-null,
  non-empty, has no null element, has >= MIN_STEPS values, every value finite with
  0 < v < MAX_W, and is not constant. Rows failing a list/value condition are counted by reason in
  build_stats.json; nothing is filled or interpolated.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adastra_pq as pq  # noqa: E402

DATASET_ID = "hf_adastra_genoa_job_node_power_trace_f64"
SERIES_ID = "node_power_w_f64"
FILE_SIZE = 1330883394
NUM_ROW_GROUPS = 40
NUM_ROWS = 110644
SMALL_COLS = ("partition", "num_nodes_alloc", "job_id")
POWER_COL = "node_power_consumption.list.element"
POWER_TAG = "node_power_consumption"
EXPECT = {  # path: (physical type, max_rep, max_def)
    "partition": (pq.BYTE_ARRAY, 0, 1),
    "num_nodes_alloc": (pq.INT64, 0, 1),
    "job_id": (pq.DOUBLE, 0, 1),
    POWER_COL: (pq.DOUBLE, 1, 3),
}
PARTITION = b"genoa"
MIN_STEPS = 1000
MAX_W = 5000.0


class CheckError(ValueError):
    pass


def load_meta(footer_path):
    meta = pq.parse_footer(Path(footer_path).read_bytes())
    if meta[3] != NUM_ROWS:
        raise CheckError(f"footer rows {meta[3]} != pinned {NUM_ROWS}")
    leaves = pq.leaf_levels(meta)
    for path, (pt, mr, md) in EXPECT.items():
        if path not in leaves:
            raise CheckError(f"column {path} missing from schema")
        el, r, d = leaves[path]
        if (el.get(1), r, d) != (pt, mr, md):
            raise CheckError(f"column {path}: type/levels {(el.get(1), r, d)} != {(pt, mr, md)}")
    rgs = pq.row_groups(meta)
    if len(rgs) != NUM_ROW_GROUPS or sum(rg["num_rows"] for rg in rgs) != NUM_ROWS:
        raise CheckError("row group layout differs from the pinned file")
    for i, rg in enumerate(rgs):
        for path in (*SMALL_COLS, POWER_COL):
            c = rg["columns"][path]
            if c["codec"] not in (0, 6):
                raise CheckError(f"rg{i} {path}: unsupported codec {c['codec']}")
            if c["start"] < 4 or c["start"] + c["compressed"] > FILE_SIZE:
                raise CheckError(f"rg{i} {path}: chunk outside the file")
    return meta, leaves, rgs


def chunk_file(dldir, rg, path):
    tag = POWER_TAG if path == POWER_COL else path
    return Path(dldir) / f"rg{rg:02d}.{tag}.bin"


def read_col(dldir, leaves, rgs, i, path, stats=None):
    el, r, d = leaves[path]
    col = rgs[i]["columns"][path]
    buf = chunk_file(dldir, i, path).read_bytes()
    vals, reps, defs = pq.read_chunk_levels(buf, col, el, r, d, stats)
    if r == 0:
        if len(defs) != rgs[i]["num_rows"]:
            raise CheckError(f"rg{i} {path}: {len(defs)} levels != {rgs[i]['num_rows']} rows")
        # expand to one entry per row, None for nulls
        it = iter(vals)
        vals = [next(it) if dl == d else None for dl in defs]
    return vals, reps, defs


def small_columns(dldir, leaves, rgs, i):
    return {p: read_col(dldir, leaves, rgs, i, p)[0] for p in SMALL_COLS}


def genoa_row_groups(dldir, leaves, rgs):
    out = []
    for i in range(len(rgs)):
        part = read_col(dldir, leaves, rgs, i, "partition")[0]
        if PARTITION in part:
            out.append(i)
    return out


def select_row_group(dldir, leaves, rgs, i, reasons: Counter, page_stats=None):
    """Yield (row_in_rg, job_id, array('d')) for every kept job of row group i."""
    small = small_columns(dldir, leaves, rgs, i)
    vals, reps, defs = read_col(dldir, leaves, rgs, i, POWER_COL, page_stats)
    rows = pq.split_lists(reps, defs, 3)
    if len(rows) != rgs[i]["num_rows"]:
        raise CheckError(f"rg{i}: power list rows {len(rows)} != {rgs[i]['num_rows']}")
    off = 0
    for k, (status, nv, nnull) in enumerate(rows):
        seg = vals[off : off + nv]
        off += nv
        if small["partition"][k] != PARTITION:
            continue
        if small["num_nodes_alloc"][k] != 1:
            reasons["skip_multi_or_null_nodes"] += 1
            continue
        reasons["genoa_single_node_rows"] += 1
        if status != "list":
            reasons[f"excluded_{status}_list"] += 1
            continue
        if nnull:
            reasons["excluded_null_element"] += 1
            continue
        if nv < MIN_STEPS:
            reasons["excluded_short_lt_min_steps"] += 1
            continue
        if not all(math.isfinite(x) and 0.0 < x < MAX_W for x in seg):
            reasons["excluded_implausible_value"] += 1
            continue
        if min(seg) == max(seg):
            reasons["excluded_constant"] += 1
            continue
        jid = small["job_id"][k]
        if jid is None or jid != int(jid) or jid <= 0:
            raise CheckError(f"rg{i} row {k}: job_id {jid!r} is not a positive integer")
        reasons["kept"] += 1
        yield k, int(jid), seg
    if off != len(vals):
        raise CheckError(f"rg{i}: {len(vals) - off} power values left after the last row")


# ---------------------------------------------------------------- commands --


def cmd_footer_len(tail8):
    print(pq.footer_length(Path(tail8).read_bytes()))


def cmd_plan_small(footer, size):
    if int(size) != FILE_SIZE:
        raise CheckError("file size differs from the pinned size")
    _, _, rgs = load_meta(footer)
    for i, rg in enumerate(rgs):
        for p in SMALL_COLS:
            c = rg["columns"][p]
            print(f"{i}\t{p}\t{c['start']}\t{c['compressed']}")


def cmd_plan_power(footer, size, dldir):
    if int(size) != FILE_SIZE:
        raise CheckError("file size differs from the pinned size")
    _, leaves, rgs = load_meta(footer)
    for i in genoa_row_groups(dldir, leaves, rgs):
        c = rgs[i]["columns"][POWER_COL]
        print(f"{i}\t{POWER_TAG}\t{c['start']}\t{c['compressed']}")


def cmd_check(dldir, size):
    if int(size) != FILE_SIZE:
        raise CheckError("file size differs from the pinned size")
    _, leaves, rgs = load_meta(Path(dldir) / "footer.bin")
    # every selector chunk decodes with one entry per row and no unexpected nulls
    for i in range(len(rgs)):
        small = small_columns(dldir, leaves, rgs, i)
        for p, v in small.items():
            if any(x is None for x in v):
                raise CheckError(f"rg{i} {p}: null selector values")
        if any(x not in (b"genoa", b"mi250") for x in small["partition"]):
            raise CheckError(f"rg{i}: unexpected partition value")
    reasons: Counter = Counter()
    pages: dict = {}
    nvals = 0
    gl = genoa_row_groups(dldir, leaves, rgs)
    if not gl:
        raise CheckError("no row group contains genoa rows")
    for i in gl:
        for _, _, seg in select_row_group(dldir, leaves, rgs, i, reasons, pages):
            nvals += len(seg)
    if reasons["kept"] < 1000 or nvals < 1_000_000:
        raise CheckError(f"selection too small: {dict(reasons)} values={nvals}")
    print(f"check ok genoa_row_groups={len(gl)} kept_jobs={reasons['kept']} values={nvals} "
          f"reasons={dict(sorted(reasons.items()))} pages={pages}")


def cmd_build(data_root):
    root = Path(data_root)
    dldir = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    flt_dir = root / "filtered" / DATASET_ID
    _, leaves, rgs = load_meta(dldir / "footer.bin")
    if out_dir.exists():
        for f in out_dir.glob("*.bin"):
            f.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    flt_dir.mkdir(parents=True, exist_ok=True)
    reasons: Counter = Counter()
    pages: dict = {}
    rows = []
    seen = set()
    gl = genoa_row_groups(dldir, leaves, rgs)
    for i in gl:
        for k, jid, seg in select_row_group(dldir, leaves, rgs, i, reasons, pages):
            if jid in seen:
                raise CheckError(f"duplicate job_id {jid}")
            seen.add(jid)
            blob = seg.tobytes() if sys.byteorder == "little" else _swap(seg)
            name = f"job{jid}.bin"
            tmp = out_dir / (name + ".tmp")
            tmp.write_bytes(blob)
            os.replace(tmp, out_dir / name)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(blob),
                "value_count": len(seg),
                "job_id": jid,
                "row_group": i,
                "row_in_row_group": k,
                "min": min(seg),
                "max": max(seg),
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
    if not rows:
        raise CheckError("no jobs selected")
    tmp = idx_dir / "samples.jsonl.tmp"
    with open(tmp, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, idx_dir / "samples.jsonl")
    counts = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "genoa_row_groups": gl,
        "sample_count": len(rows),
        "total_values": sum(counts),
        "total_size_bytes": 8 * sum(counts),
        "median_values": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "min_values": counts[0],
        "max_values": counts[-1],
        "value_min": min(r["min"] for r in rows),
        "value_max": max(r["max"] for r in rows),
        "selection_reasons": dict(sorted(reasons.items())),
        "page_kinds": pages,
    }
    (flt_dir / "build_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps(stats, sort_keys=True))


def _swap(seg):  # pragma: no cover - big-endian hosts only
    c = seg.__copy__()
    c.byteswap()
    return c.tobytes()


def main(argv):
    try:
        if argv[:1] == ["footer-len"] and len(argv) == 2:
            cmd_footer_len(argv[1])
        elif argv[:1] == ["plan-small"] and len(argv) == 3:
            cmd_plan_small(argv[1], argv[2])
        elif argv[:1] == ["plan-power"] and len(argv) == 4:
            cmd_plan_power(argv[1], argv[2], argv[3])
        elif argv[:1] == ["check"] and len(argv) == 3:
            cmd_check(argv[1], argv[2])
        elif argv[:1] == ["build"] and len(argv) == 2:
            cmd_build(argv[1])
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except (CheckError, pq.ParquetError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
