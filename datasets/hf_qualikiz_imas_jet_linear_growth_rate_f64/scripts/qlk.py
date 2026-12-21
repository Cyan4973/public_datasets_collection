"""IMAS QuaLiKiz-v2.6.2 JET instability spectra: footer checks, chunk checks, build.

Subcommands (all pure stdlib, local files only):

  plan         derive the pinned column-chunk plan (chunks.tsv) from the footer
  check-footer validate the downloaded footer and compare it to chunks.tsv
  check-chunk  fully decode one downloaded column chunk and validate it
  build        emit one little-endian float64 sample per selected publisher
               row group and series, plus the sample index and ingest stats

Source: output_IMAS_test.parquet of the Hugging Face mirror
Zenodo-ML/IMAS-QuaLiKiz-v2.6.2-JET-Plasma-Profile-Instability-Spectra at
revision f80b0c96028c2194695770327027451c95132815 (byte mirror of Zenodo
10.5281/zenodo.17512415). Only the Parquet footer and the selected column
chunks are fetched (HTTP range requests); the 2.09 GB file is never
downloaded whole.
"""

import argparse
import hashlib
import json
import math
import os
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import qlkpq as pq  # noqa: E402

DATASET_ID = "hf_qualikiz_imas_jet_linear_growth_rate_f64"
FILE_SIZE = 2091748753
FOOTER_TAIL_BYTES = 457331  # 457,323-byte FileMetaData + 4-byte length + PAR1
FOOTER_TAIL_SHA256 = "c1a3caef403bf3f57d9b913e09c25c70b3394d14d92cc9982742c39319e46785"
TOTAL_ROWS = 601104384
NUM_ROW_GROUPS = 510
ROWS_PER_FULL_RG = 1179936
NK = 18  # binormal wavenumbers per QuaLiKiz evaluation
EVALS_PER_FULL_RG = ROWS_PER_FULL_RG // NK  # 65,552
SCHEMA = [
    ("index", pq.INT64),
    ("binormal_component_norm", pq.DOUBLE),
    ("growth_rate_norm_0", pq.DOUBLE),
    ("frequency_norm_0", pq.DOUBLE),
    ("growth_rate_norm_1", pq.DOUBLE),
    ("frequency_norm_1", pq.DOUBLE),
    ("instability", pq.INT64),
]
ALIGN_COLUMN = "index"
ALIGN_ROW_GROUPS = list(range(0, 510, 10))
# series_id -> (source column, selected publisher row groups)
SERIES = {
    "growth_rate_norm_0_f64": ("growth_rate_norm_0", list(range(0, 510, 10))),
    "frequency_norm_0_f64": ("frequency_norm_0", list(range(0, 510, 20))),
}
PLAN_HEADER = ["row_group", "column", "offset", "length", "uncompressed", "num_values", "purpose", "local_name"]


class QlkError(Exception):
    pass


def local_name(rg, column):
    return f"rg{rg:03d}_{column}.bin"


def wanted_chunks():
    """Ordered list of (row_group, column, purpose)."""
    out = []
    for rg in ALIGN_ROW_GROUPS:
        out.append((rg, ALIGN_COLUMN, "alignment_check"))
    for sid, (col, rgs) in SERIES.items():
        for rg in rgs:
            out.append((rg, col, sid))
    return out


# ------------------------------------------------------------------ footer --


def load_footer(path):
    tail = open(path, "rb").read()
    if len(tail) != FOOTER_TAIL_BYTES:
        raise QlkError(f"footer tail is {len(tail)} bytes, expected {FOOTER_TAIL_BYTES}")
    sha = hashlib.sha256(tail).hexdigest()
    if sha != FOOTER_TAIL_SHA256:
        raise QlkError(f"footer tail sha256 {sha} != pinned {FOOTER_TAIL_SHA256}")
    meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
    if meta_len + 8 != len(tail):
        raise QlkError("footer tail does not start exactly at FileMetaData")
    meta = pq.read_footer(tail)
    return meta


def check_meta(meta):
    if meta[3] != TOTAL_ROWS:
        raise QlkError(f"num_rows {meta[3]} != {TOTAL_ROWS}")
    if len(meta[4]) != NUM_ROW_GROUPS:
        raise QlkError(f"{len(meta[4])} row groups != {NUM_ROW_GROUPS}")
    leaves = pq.schema_leaves(meta)
    names = [el[4].decode() for el in meta[2][1:]]
    if names != [n for n, _ in SCHEMA]:
        raise QlkError(f"schema column order {names}")
    for n, t in SCHEMA:
        if leaves[n] != (t, 1):
            raise QlkError(f"column {n} has (type, repetition) {leaves[n]}, expected ({t}, OPTIONAL)")
    chunks = pq.column_chunks(meta, [n for n, _ in SCHEMA])
    total = 0
    first_eval = 0
    layout = []
    for rg, (nrows, cols) in enumerate(chunks):
        if nrows % NK:
            raise QlkError(f"row group {rg} has {nrows} rows, not a multiple of {NK}")
        if rg < NUM_ROW_GROUPS - 1 and nrows != ROWS_PER_FULL_RG:
            raise QlkError(f"row group {rg} has {nrows} rows, expected {ROWS_PER_FULL_RG}")
        for n, c in cols.items():
            if c["codec"] != 6:
                raise QlkError(f"rg {rg} column {n} codec {c['codec']} is not ZSTD")
            if c["num_values"] != nrows:
                raise QlkError(f"rg {rg} column {n} num_values {c['num_values']} != rows {nrows}")
            if c["null_count"] not in (0, None):
                raise QlkError(f"rg {rg} column {n} has {c['null_count']} nulls")
            if c["start"] + c["length"] > FILE_SIZE - FOOTER_TAIL_BYTES:
                raise QlkError(f"rg {rg} column {n} overlaps the footer")
        layout.append({"rows": nrows, "first_eval": first_eval, "cols": cols})
        first_eval += nrows // NK
        total += nrows
    if total != TOTAL_ROWS:
        raise QlkError("row group rows do not sum to num_rows")
    return layout


def plan_rows(layout):
    rows = []
    for rg, col, purpose in wanted_chunks():
        c = layout[rg]["cols"][col]
        rows.append({
            "row_group": rg, "column": col, "offset": c["start"], "length": c["length"],
            "uncompressed": c["uncompressed"], "num_values": c["num_values"],
            "purpose": purpose, "local_name": local_name(rg, col),
        })
    return rows


def read_plan(path):
    rows = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != PLAN_HEADER:
            raise QlkError(f"bad plan header {header}")
        for line in fh:
            if not line.strip():
                continue
            f = line.rstrip("\n").split("\t")
            r = dict(zip(PLAN_HEADER, f))
            for k in ("row_group", "offset", "length", "uncompressed", "num_values"):
                r[k] = int(r[k])
            rows.append(r)
    return rows


def compare_plan(layout, plan):
    expected = plan_rows(layout)
    if len(expected) != len(plan):
        raise QlkError(f"plan has {len(plan)} rows, footer-derived plan has {len(expected)}")
    for a, b in zip(expected, plan):
        if a != b:
            raise QlkError(f"plan row mismatch: footer {a} vs pinned {b}")


# ------------------------------------------------------------------ chunks --


def decode_plan_chunk(path, prow, layout_entry=None):
    """Decode one downloaded chunk described by a plan row. Returns array."""
    buf = open(path, "rb").read()
    if len(buf) != prow["length"]:
        raise QlkError(f"{path}: {len(buf)} bytes, expected {prow['length']}")
    ptype = pq.INT64 if prow["column"] == ALIGN_COLUMN else pq.DOUBLE
    info = {
        "type": ptype, "codec": 6, "num_values": prow["num_values"],
        "uncompressed": prow["uncompressed"], "start": prow["offset"], "length": prow["length"],
    }
    stats = {}
    defs, values = pq.decode_chunk(buf, info, 1, stats)
    if len(defs) != prow["num_values"] or defs.count(1) != len(defs):
        raise QlkError(f"{path}: nulls present")
    if len(values) != prow["num_values"]:
        raise QlkError(f"{path}: decoded {len(values)} values, expected {prow['num_values']}")
    return values, stats


def check_alignment(values, rg):
    first = rg * EVALS_PER_FULL_RG
    n = len(values)
    if n % NK:
        raise QlkError(f"rg {rg}: {n} rows not a multiple of {NK}")
    for i in range(0, n, NK):
        e = first + i // NK
        for j in range(i, i + NK):
            if values[j] != e:
                raise QlkError(f"rg {rg}: index[{j}]={values[j]} != evaluation {e}")
    return first, n // NK


def double_stats(values):
    n = len(values)
    nonfinite = 0
    zeros = 0
    negzeros = 0
    negative = 0
    lo = math.inf
    hi = -math.inf
    for x in values:
        if x != x or x in (math.inf, -math.inf):
            nonfinite += 1
            continue
        if x == 0.0:
            zeros += 1
            if math.copysign(1.0, x) < 0:
                negzeros += 1
        elif x < 0:
            negative += 1
        if x < lo:
            lo = x
        if x > hi:
            hi = x
    return {
        "value_count": n, "nonfinite": nonfinite, "zero_count": zeros,
        "negative_zero_count": negzeros, "negative_count": negative,
        "zero_fraction": zeros / n if n else 0.0, "min": lo, "max": hi,
    }


def check_series_values(sid, values, st):
    if st["nonfinite"]:
        raise QlkError(f"{sid}: {st['nonfinite']} NaN/inf values (fatal; none expected)")
    if st["min"] == st["max"]:
        raise QlkError(f"{sid}: constant sample")
    if st["zero_fraction"] >= 0.999:
        raise QlkError(f"{sid}: degenerate sample ({st['zero_fraction']:.4f} zeros)")
    if sid.startswith("growth_rate") and st["negative_count"]:
        raise QlkError(f"{sid}: {st['negative_count']} negative growth rates (QuaLiKiz returns >= 0)")


# ------------------------------------------------------------------- build --


def cmd_plan(args):
    meta = load_footer(args.footer)
    layout = check_meta(meta)
    rows = plan_rows(layout)
    with open(args.out, "w") as fh:
        fh.write("\t".join(PLAN_HEADER) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[k]) for k in PLAN_HEADER) + "\n")
    print(f"plan rows={len(rows)} bytes={sum(r['length'] for r in rows)}")


def cmd_check_footer(args):
    meta = load_footer(args.footer)
    layout = check_meta(meta)
    compare_plan(layout, read_plan(args.plan))
    print(f"footer_ok rows={meta[3]} row_groups={len(meta[4])} created_by={meta.get(6, b'').decode()} plan_matches=1")


def cmd_check_chunk(args):
    plan = read_plan(args.plan)
    prow = next((r for r in plan if r["local_name"] == os.path.basename(args.file)), None)
    if prow is None:
        raise QlkError(f"{args.file} is not in the plan")
    values, stats = decode_plan_chunk(args.file, prow)
    if prow["column"] == ALIGN_COLUMN:
        first, nev = check_alignment(values, prow["row_group"])
        print(f"chunk_ok {prow['local_name']} values={len(values)} evaluations={first}..{first + nev - 1} pages={stats}")
    else:
        st = double_stats(values)
        if st["nonfinite"]:
            raise QlkError(f"{args.file}: non-finite values")
        print(f"chunk_ok {prow['local_name']} values={len(values)} zero_fraction={st['zero_fraction']:.4f} "
              f"min={st['min']!r} max={st['max']!r} pages={stats}")


def cmd_build(args):
    dl = args.downloads
    root = args.data_root
    meta = load_footer(os.path.join(dl, "output_IMAS_test.footer.bin"))
    layout = check_meta(meta)
    plan = read_plan(args.plan)
    compare_plan(layout, plan)
    by_key = {(r["row_group"], r["column"]): r for r in plan}

    aligned = {}
    for rg in ALIGN_ROW_GROUPS:
        prow = by_key[(rg, ALIGN_COLUMN)]
        values, _ = decode_plan_chunk(os.path.join(dl, prow["local_name"]), prow)
        aligned[rg] = check_alignment(values, rg)

    sample_root = os.path.join(root, "samples", DATASET_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    index_rows = []
    summary = {}
    for sid, (col, rgs) in SERIES.items():
        sdir = os.path.join(sample_root, sid)
        os.makedirs(sdir, exist_ok=True)
        for f in os.listdir(sdir):
            if f.endswith(".bin") or f.endswith(".tmp"):
                os.remove(os.path.join(sdir, f))
        agg = {"samples": 0, "values": 0, "bytes": 0, "zeros": 0, "min": math.inf, "max": -math.inf}
        for rg in rgs:
            prow = by_key[(rg, col)]
            values, pages = decode_plan_chunk(os.path.join(dl, prow["local_name"]), prow)
            if not isinstance(values, array) or values.typecode != "d":
                raise QlkError("expected array('d')")
            if rg not in aligned:
                raise QlkError(f"row group {rg} has no alignment check")
            first, nev = aligned[rg]
            if nev * NK != len(values):
                raise QlkError(f"rg {rg}: {len(values)} values vs {nev} evaluations")
            st = double_stats(values)
            check_series_values(sid, values, st)
            out = values if sys.byteorder == "little" else array("d", values)
            if sys.byteorder != "little":
                out.byteswap()
            data = out.tobytes()
            rel = os.path.join("samples", DATASET_ID, sid, f"rg{rg:03d}.bin")
            path = os.path.join(root, rel)
            with open(path + ".tmp", "wb") as fh:
                fh.write(data)
            os.replace(path + ".tmp", path)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "endianness": "little",
                "float_format": "ieee754", "element_size_bytes": 8,
                "sample_size_bytes": len(data), "value_count": len(values),
                "source_column": col, "row_group": rg,
                "first_evaluation_index": first, "evaluation_count": nev,
                "wavenumbers_per_evaluation": NK,
                "zero_fraction": round(st["zero_fraction"], 6),
                "negative_zero_count": st["negative_zero_count"],
                "min": st["min"], "max": st["max"],
                "sha256": hashlib.sha256(data).hexdigest(),
            })
            agg["samples"] += 1
            agg["values"] += len(values)
            agg["bytes"] += len(data)
            agg["zeros"] += st["zero_count"]
            agg["min"] = min(agg["min"], st["min"])
            agg["max"] = max(agg["max"], st["max"])
            print(f"sample {sid} rg={rg:03d} evals={first}..{first + nev - 1} values={len(values)} "
                  f"zeros={st['zero_fraction']:.4f} min={st['min']!r} max={st['max']!r} pages={pages}", flush=True)
        agg["zero_fraction"] = agg["zeros"] / agg["values"]
        summary[sid] = agg
    with open(os.path.join(index_dir, "samples.jsonl.tmp"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump({"dataset_id": DATASET_ID, "series": summary,
                   "alignment_row_groups": ALIGN_ROW_GROUPS}, fh, indent=2, sort_keys=True)
    for sid, a in summary.items():
        print(f"series {sid} samples={a['samples']} values={a['values']} bytes={a['bytes']} "
              f"zero_fraction={a['zero_fraction']:.4f} min={a['min']!r} max={a['max']!r}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--footer", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-footer")
    p.add_argument("--footer", required=True)
    p.add_argument("--plan", required=True)
    p = sub.add_parser("check-chunk")
    p.add_argument("--file", required=True)
    p.add_argument("--plan", required=True)
    p = sub.add_parser("build")
    p.add_argument("--plan", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    try:
        {"plan": cmd_plan, "check-footer": cmd_check_footer,
         "check-chunk": cmd_check_chunk, "build": cmd_build}[args.cmd](args)
    except (QlkError, pq.ParquetError) as e:
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
