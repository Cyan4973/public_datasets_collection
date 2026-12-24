"""LBNL associated-particle-imaging LaBr3 gamma event energy: plan, checks, build.

Subcommands (pure stdlib, local files only):

  plan          derive the pinned column-chunk plan (chunks.tsv) from the 13
                pinned footers
  check-footer  validate one downloaded footer (size, sha256, schema, codec,
                LaBr statistics) and compare it to files.tsv and chunks.tsv
  check-chunk   fully decode one downloaded column chunk and validate it
  build         emit one little-endian float64 sample per calibration segment
                of a run (the run's `energy` rows in stored order, split only
                where the energy_orig -> energy map switches), plus the index

Source: the 13 RUN-2024-08-21-000NN-00001-pandas.parquet files of the Hugging
Face mirror Zenodo-ML/In-Situ-3D-Elemental-Imager-Planetary-Missions-Active-
Neutron-Interrogation at revision 5e6c9adef4e3fa791275ff2e13053480b1dc9212
(mirror of Zenodo 10.5281/zenodo.16755967, CC BY 4.0). Only the footers and
the `energy`, `energy_orig` and `LaBr[y/n]` column chunks are fetched.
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
import lbnlpq as pq  # noqa: E402

DATASET_ID = "zenodoml_lbnl_api_labr3_gamma_event_energy_f64"
SERIES_ID = "gamma_event_energy_mev_f64"
SCHEMA = [
    ("dt", pq.DOUBLE), ("A", pq.INT64), ("B", pq.INT64), ("C", pq.INT64), ("D", pq.INT64),
    ("energy", pq.DOUBLE), ("energy_orig", pq.DOUBLE), ("LaBr[y/n]", pq.BOOLEAN),
    ("X", pq.DOUBLE), ("Y", pq.DOUBLE), ("Z", pq.DOUBLE),
]
# column -> (short key for file names, purpose)
COLUMNS = {
    "energy": ("energy", "sample"),
    "energy_orig": ("energy_orig", "calibration_check"),
    "LaBr[y/n]": ("labr", "detector_flag_check"),
}
COL_TYPES = dict(SCHEMA)
FILES_HEADER = ["run", "file", "size", "lfs_sha256", "footer_bytes", "footer_sha256",
                "num_rows", "num_row_groups", "codec"]
PLAN_HEADER = ["run", "row_group", "column", "offset", "length", "uncompressed",
               "num_values", "codec", "local_name"]
# Physical plausibility envelope for calibrated LaBr3 energies (MeV, inferred).
ENERGY_LO, ENERGY_HI = 0.0, 20.0
# Calibration segments: three runs switch, once each, to the same calibration
# curve shifted by a constant channel offset (a mid-run recalibration). Each
# segment becomes its own sample so no sample mixes two channel -> energy maps.
# The split rows are re-derived from the data and must equal this pin.
EXPECTED_SPLITS = {"00012": [3801019], "00013": [3501265], "00018": [1389580]}
MIN_SEG_ROWS = 100_000
MIN_SHARED = 10_000
# Footer provenance. The HF import commit re-encoded 12 of the 13 files with
# Arrow 26.0.1 (ZSTD, 824,686-row row groups); only RUN-00020 keeps the
# authors' parquet-cpp-arrow 16.1.0 encoding (SNAPPY, 1,048,576-row groups).
# Every footer keeps the authors' pandas metadata, which pins the row order
# (RangeIndex 0..num_rows step 1) and the energy dtype (float64).
CREATED_BY_DEFAULT = "parquet-cpp-arrow version 26.0.1"
CREATED_BY = {"00020": "parquet-cpp-arrow version 16.1.0"}
PANDAS_CREATOR = {"library": "pyarrow", "version": "16.1.0"}
PANDAS_VERSION = "2.2.2"


def _text(v):
    return v.decode("utf-8") if isinstance(v, (bytes, bytearray)) else v


def check_provenance(meta, frow):
    """Pin created_by and the authors' pandas metadata (row order, dtype)."""
    run = frow["run"]
    want = CREATED_BY.get(run, CREATED_BY_DEFAULT)
    got = _text(meta.get(6))
    if got != want:
        raise LbnlError(f"run {run}: created_by {got!r} != {want!r}")
    kv = {_text(it.get(1)): _text(it.get(2)) for it in (meta.get(5) or [])}
    if "pandas" not in kv:
        raise LbnlError(f"run {run}: footer has no pandas metadata")
    try:
        p = json.loads(kv["pandas"])
    except ValueError as exc:
        raise LbnlError(f"run {run}: pandas metadata is not JSON: {exc}") from None
    if p.get("creator") != PANDAS_CREATOR or p.get("pandas_version") != PANDAS_VERSION:
        raise LbnlError(f"run {run}: pandas creator {p.get('creator')} / {p.get('pandas_version')}")
    idx = p.get("index_columns")
    if not (isinstance(idx, list) and len(idx) == 1 and isinstance(idx[0], dict)
            and idx[0].get("kind") == "range" and idx[0].get("start") == 0
            and idx[0].get("stop") == frow["num_rows"] and idx[0].get("step") == 1):
        raise LbnlError(f"run {run}: pandas index {idx!r} is not RangeIndex(0, num_rows, 1)")
    en = [c for c in p.get("columns", []) if c.get("name") == "energy"]
    if len(en) != 1 or en[0].get("numpy_type") != "float64" or en[0].get("pandas_type") != "float64":
        raise LbnlError(f"run {run}: pandas energy column {en!r} is not float64")


def sample_name(run, seg):
    return f"run_{run}_cal{seg}.bin"


class LbnlError(Exception):
    pass


def footer_name(run):
    return f"r{run}.footer.bin"


def chunk_name(run, rg, column):
    return f"r{run}_rg{rg:02d}_{COLUMNS[column][0]}.bin"


def read_tsv(path, header, ints):
    rows = []
    with open(path) as fh:
        got = fh.readline().rstrip("\n").split("\t")
        if got != header:
            raise LbnlError(f"{path}: bad header {got}")
        for line in fh:
            if not line.strip():
                continue
            r = dict(zip(header, line.rstrip("\n").split("\t")))
            for k in ints:
                r[k] = int(r[k])
            rows.append(r)
    return rows


def read_files(path):
    rows = read_tsv(path, FILES_HEADER, ("size", "footer_bytes", "num_rows", "num_row_groups", "codec"))
    if len(rows) != 13 or len({r["run"] for r in rows}) != 13:
        raise LbnlError("files.tsv must list the 13 distinct runs")
    return rows


def read_plan(path):
    return read_tsv(path, PLAN_HEADER, ("row_group", "offset", "length", "uncompressed", "num_values", "codec"))


# ------------------------------------------------------------------ footer --


def load_footer(path, frow):
    tail = open(path, "rb").read()
    if len(tail) != frow["footer_bytes"]:
        raise LbnlError(f"{path}: {len(tail)} bytes, expected {frow['footer_bytes']}")
    sha = hashlib.sha256(tail).hexdigest()
    if sha != frow["footer_sha256"]:
        raise LbnlError(f"{path}: sha256 {sha} != pinned {frow['footer_sha256']}")
    meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
    if meta_len + 8 != len(tail):
        raise LbnlError(f"{path}: tail does not start exactly at FileMetaData")
    return pq.read_footer(tail)


def check_meta(meta, frow):
    """Validate schema, row counts, codec and LaBr statistics; return layout."""
    if meta[3] != frow["num_rows"]:
        raise LbnlError(f"run {frow['run']}: num_rows {meta[3]} != {frow['num_rows']}")
    if len(meta[4]) != frow["num_row_groups"]:
        raise LbnlError(f"run {frow['run']}: {len(meta[4])} row groups != {frow['num_row_groups']}")
    check_provenance(meta, frow)
    leaves = pq.schema_leaves(meta)
    if [(n, t) for n, t, _ in leaves] != SCHEMA:
        raise LbnlError(f"run {frow['run']}: schema {leaves}")
    if any(rep != 1 for _, _, rep in leaves):
        raise LbnlError(f"run {frow['run']}: expected all-OPTIONAL leaves")
    chunks = pq.column_chunks(meta, list(COLUMNS))
    total = 0
    data_end = frow["size"] - frow["footer_bytes"]
    layout = []
    for rg, (nrows, cols) in enumerate(chunks):
        for n, c in cols.items():
            if c["codec"] != frow["codec"]:
                raise LbnlError(f"run {frow['run']} rg {rg} {n}: codec {c['codec']} != {frow['codec']}")
            if c["type"] != COL_TYPES[n]:
                raise LbnlError(f"run {frow['run']} rg {rg} {n}: type {c['type']}")
            if c["num_values"] != nrows:
                raise LbnlError(f"run {frow['run']} rg {rg} {n}: num_values {c['num_values']} != {nrows}")
            if c["null_count"] != 0:
                raise LbnlError(f"run {frow['run']} rg {rg} {n}: null_count {c['null_count']}")
            if c["start"] < 4 or c["start"] + c["length"] > data_end:
                raise LbnlError(f"run {frow['run']} rg {rg} {n}: chunk outside the data area")
        lab = cols["LaBr[y/n]"]
        if lab["stat_min"] != b"\x01" or lab["stat_max"] != b"\x01":
            raise LbnlError(f"run {frow['run']} rg {rg}: footer says LaBr[y/n] is not always True")
        layout.append({"rows": nrows, "cols": cols})
        total += nrows
    if total != meta[3]:
        raise LbnlError(f"run {frow['run']}: row groups do not sum to num_rows")
    return layout


def plan_rows(run, layout, codec):
    rows = []
    for rg, ent in enumerate(layout):
        for col in COLUMNS:
            c = ent["cols"][col]
            rows.append({
                "run": run, "row_group": rg, "column": col, "offset": c["start"],
                "length": c["length"], "uncompressed": c["uncompressed"],
                "num_values": c["num_values"], "codec": codec,
                "local_name": chunk_name(run, rg, col),
            })
    return rows


def compare_plan(run, layout, codec, plan):
    exp = plan_rows(run, layout, codec)
    got = [r for r in plan if r["run"] == run]
    if exp != got:
        raise LbnlError(f"run {run}: footer-derived plan differs from pinned chunks.tsv")


# ------------------------------------------------------------------ chunks --


def decode_plan_chunk(path, prow):
    buf = open(path, "rb").read()
    if len(buf) != prow["length"]:
        raise LbnlError(f"{path}: {len(buf)} bytes, expected {prow['length']}")
    info = {
        "type": COL_TYPES[prow["column"]], "codec": prow["codec"],
        "num_values": prow["num_values"], "uncompressed": prow["uncompressed"],
        "length": prow["length"],
    }
    stats = {}
    defs, values = pq.decode_chunk(buf, info, 1, stats)
    if len(defs) != prow["num_values"] or defs.count(1) != len(defs):
        raise LbnlError(f"{path}: nulls present")
    if len(values) != prow["num_values"]:
        raise LbnlError(f"{path}: decoded {len(values)} values, expected {prow['num_values']}")
    return values, stats


def check_energy_chunk(values, label, stat_min=None, stat_max=None):
    lo = min(values)
    hi = max(values)
    for x in (lo, hi):
        if x != x or math.isinf(x):
            raise LbnlError(f"{label}: non-finite energy")
    if any(x != x for x in values):
        raise LbnlError(f"{label}: NaN energy")
    if not (ENERGY_LO < lo and hi < ENERGY_HI):
        raise LbnlError(f"{label}: energy range [{lo!r}, {hi!r}] outside ({ENERGY_LO}, {ENERGY_HI}) MeV")
    if stat_min is not None and struct.pack("<d", lo) != stat_min:
        raise LbnlError(f"{label}: decoded min {lo!r} != footer {struct.unpack('<d', stat_min)[0]!r}")
    if stat_max is not None and struct.pack("<d", hi) != stat_max:
        raise LbnlError(f"{label}: decoded max {hi!r} != footer {struct.unpack('<d', stat_max)[0]!r}")
    return lo, hi


def calibration_segments(orig, energy, label):
    """Split one run's rows into calibration segments.

    Rule: scan rows in stored order keeping an energy_orig -> energy map; the
    first row whose channel is already in the map with a different energy opens
    a new segment (fresh map). Every segment is therefore a single-valued
    channel -> energy calibration. Each switch must be a global, rigid shift of
    the same calibration curve, otherwise it is fatal (it could be mixed
    detectors or a different quantity rather than a recalibration):
      * every segment holds >= MIN_SEG_ROWS rows;
      * consecutive segments share >= MIN_SHARED channels and disagree on ALL
        of them (no channel keeps its energy across the switch);
      * the new segment's energies are the old segment's energies at a single
        constant integer channel offset, for >= 90% of its channels.
    Returns [(start, end, cal, offset_vs_previous_or_None)].
    """
    if len(orig) != len(energy):
        raise LbnlError(f"{label}: energy_orig/energy length mismatch")
    bounds = [0]
    cal = {}
    for i, (k, v) in enumerate(zip(orig, energy)):
        prev = cal.setdefault(k, v)
        if prev != v:
            bounds.append(i)
            cal = {k: v}
    bounds.append(len(orig))
    segs = []
    for s, t in zip(bounds, bounds[1:]):
        c = {}
        for k, v in zip(orig[s:t], energy[s:t]):
            c.setdefault(k, v)
        if t - s < MIN_SEG_ROWS:
            raise LbnlError(f"{label}: calibration segment [{s},{t}) has only {t - s} rows")
        off = None
        if segs:
            pc = segs[-1][2]
            shared = [k for k in c if k in pc]
            if len(shared) < MIN_SHARED:
                raise LbnlError(f"{label}: segment at row {s} shares only {len(shared)} channels")
            keep = sum(1 for k in shared if pc[k] == c[k])
            if keep:
                raise LbnlError(f"{label}: switch at row {s} keeps {keep} channel energies (not global)")
            inv = {}
            for k, v in pc.items():
                if inv.setdefault(v, k) != k:
                    raise LbnlError(f"{label}: previous segment maps two channels to energy {v!r}")
            offs = {k - inv[v] for k, v in c.items() if v in inv}
            matched = sum(1 for v in c.values() if v in inv)
            if len(offs) != 1 or matched < 0.9 * len(c):
                raise LbnlError(f"{label}: switch at row {s} is not a rigid channel shift "
                                f"(offsets {sorted(offs)[:5]}, matched {matched}/{len(c)})")
            off = offs.pop()
            if off != int(off) or off == 0:
                raise LbnlError(f"{label}: switch at row {s} has channel offset {off!r}")
            off = int(off)
        segs.append((s, t, c, off))
    return segs


def check_orig_chunk(values, label):
    for x in values:
        if x != x or math.isinf(x) or x != math.floor(x):
            raise LbnlError(f"{label}: energy_orig value {x!r} is not a finite integer")


# ------------------------------------------------------------------- cmds ---


def cmd_plan(args):
    files = read_files(args.files)
    out = []
    for fr in files:
        meta = load_footer(os.path.join(args.footers, footer_name(fr["run"])), fr)
        out += plan_rows(fr["run"], check_meta(meta, fr), fr["codec"])
    with open(args.out, "w") as fh:
        fh.write("\t".join(PLAN_HEADER) + "\n")
        for r in out:
            fh.write("\t".join(str(r[k]) for k in PLAN_HEADER) + "\n")
    print(f"plan rows={len(out)} bytes={sum(r['length'] for r in out)}")


def cmd_check_footer(args):
    files = {r["run"]: r for r in read_files(args.files)}
    fr = files[args.run]
    meta = load_footer(args.footer, fr)
    layout = check_meta(meta, fr)
    compare_plan(fr["run"], layout, fr["codec"], read_plan(args.plan))
    print(f"footer_ok run={fr['run']} rows={meta[3]} row_groups={len(meta[4])} codec={fr['codec']} "
          f"created_by={meta.get(6, b'').decode()} labr_footer_stats=all_true plan_matches=1")


def cmd_check_chunk(args):
    plan = read_plan(args.plan)
    prow = next((r for r in plan if r["local_name"] == os.path.basename(args.file)), None)
    if prow is None:
        raise LbnlError(f"{args.file} is not in the plan")
    values, stats = decode_plan_chunk(args.file, prow)
    label = prow["local_name"]
    if prow["column"] == "energy":
        lo, hi = check_energy_chunk(values, label)
        print(f"chunk_ok {label} values={len(values)} min={lo!r} max={hi!r} pages={stats}")
    elif prow["column"] == "energy_orig":
        check_orig_chunk(values, label)
        print(f"chunk_ok {label} values={len(values)} min={min(values)!r} max={max(values)!r} pages={stats}")
    else:
        if values.count(1) != len(values):
            raise LbnlError(f"{label}: {len(values) - values.count(1)} non-LaBr rows")
        print(f"chunk_ok {label} values={len(values)} all_labr=1 pages={stats}")


def cmd_build(args):
    dl, root = args.downloads, args.data_root
    files = read_files(args.files)
    plan = read_plan(args.plan)
    by_key = {(r["run"], r["row_group"], r["column"]): r for r in plan}
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sample_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(sample_dir):
        if f.endswith(".bin") or f.endswith(".tmp"):
            os.remove(os.path.join(sample_dir, f))
    index_rows = []
    stats_out = {}
    for fr in files:
        run = fr["run"]
        meta = load_footer(os.path.join(dl, footer_name(run)), fr)
        layout = check_meta(meta, fr)
        compare_plan(run, layout, fr["codec"], plan)
        energy = array("d")
        orig = array("d")
        for rg, ent in enumerate(layout):
            e_row = by_key[(run, rg, "energy")]
            o_row = by_key[(run, rg, "energy_orig")]
            l_row = by_key[(run, rg, "LaBr[y/n]")]
            e, _ = decode_plan_chunk(os.path.join(dl, e_row["local_name"]), e_row)
            o, _ = decode_plan_chunk(os.path.join(dl, o_row["local_name"]), o_row)
            lab, _ = decode_plan_chunk(os.path.join(dl, l_row["local_name"]), l_row)
            if lab.count(1) != len(lab):
                raise LbnlError(f"run {run} rg {rg}: {len(lab) - lab.count(1)} non-LaBr rows")
            ec = ent["cols"]["energy"]
            check_energy_chunk(e, f"run {run} rg {rg}", ec["stat_min"], ec["stat_max"])
            check_orig_chunk(o, f"run {run} rg {rg} energy_orig")
            energy.extend(e)
            orig.extend(o)
        if len(energy) != fr["num_rows"]:
            raise LbnlError(f"run {run}: {len(energy)} values != num_rows {fr['num_rows']}")
        segs = calibration_segments(orig, energy, f"run {run}")
        splits = [s for s, _, _, _ in segs[1:]]
        if splits != EXPECTED_SPLITS.get(run, []):
            raise LbnlError(f"run {run}: calibration splits {splits} != pinned {EXPECTED_SPLITS.get(run, [])}")
        stats_out[run] = {"value_count": len(energy), "row_groups": fr["num_row_groups"], "segments": []}
        for si, (s, t, cal, off) in enumerate(segs, 1):
            seg = energy[s:t]
            keys = sorted(cal)
            monotone_breaks = sum(1 for a, b in zip(keys, keys[1:]) if cal[b] < cal[a])
            distinct = len(set(seg))
            lo, hi = min(seg), max(seg)
            if lo == hi or distinct < 1000:
                raise LbnlError(f"run {run} cal{si}: degenerate energy sample (distinct={distinct})")
            out = seg
            if sys.byteorder != "little":
                out = array("d", seg)
                out.byteswap()
            data = out.tobytes()
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, sample_name(run, si))
            path = os.path.join(root, rel)
            with open(path + ".tmp", "wb") as fh:
                fh.write(data)
            os.replace(path + ".tmp", path)
            row = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "endianness": "little",
                "float_format": "ieee754", "element_size_bytes": 8,
                "sample_size_bytes": len(data), "value_count": len(seg),
                "source_file": fr["file"], "source_column": "energy", "run": run,
                "run_rows": fr["num_rows"], "run_row_groups": fr["num_row_groups"],
                "calibration_segment": si, "calibration_segments_in_run": len(segs),
                "row_start": s, "row_end": t, "channel_offset_vs_previous_segment": off,
                "distinct_values": distinct, "calibration_channels": len(cal),
                "calibration_monotone_breaks": monotone_breaks,
                "energy_orig_min": keys[0], "energy_orig_max": keys[-1],
                "min": lo, "max": hi, "sha256": hashlib.sha256(data).hexdigest(),
            }
            index_rows.append(row)
            stats_out[run]["segments"].append({k: row[k] for k in (
                "calibration_segment", "row_start", "row_end", "channel_offset_vs_previous_segment",
                "distinct_values", "calibration_channels", "calibration_monotone_breaks",
                "energy_orig_min", "energy_orig_max", "min", "max")})
            print(f"sample run={run} cal{si}/{len(segs)} rows=[{s},{t}) values={len(seg)} distinct={distinct} "
                  f"channels={len(cal)} monotone_breaks={monotone_breaks} offset={off} "
                  f"orig=[{keys[0]!r},{keys[-1]!r}] min={lo!r} max={hi!r}", flush=True)
    tmp = os.path.join(index_dir, "samples.jsonl.tmp")
    with open(tmp, "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(index_dir, "samples.jsonl"))
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump({"dataset_id": DATASET_ID, "series_id": SERIES_ID, "runs": stats_out}, fh,
                  indent=2, sort_keys=True)
    print(f"series {SERIES_ID} samples={len(index_rows)} values={sum(r['value_count'] for r in index_rows)} "
          f"bytes={sum(r['sample_size_bytes'] for r in index_rows)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--files", required=True)
    p.add_argument("--footers", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-footer")
    p.add_argument("--run", required=True)
    p.add_argument("--footer", required=True)
    p.add_argument("--files", required=True)
    p.add_argument("--plan", required=True)
    p = sub.add_parser("check-chunk")
    p.add_argument("--file", required=True)
    p.add_argument("--plan", required=True)
    p = sub.add_parser("build")
    p.add_argument("--files", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    try:
        {"plan": cmd_plan, "check-footer": cmd_check_footer,
         "check-chunk": cmd_check_chunk, "build": cmd_build}[args.cmd](args)
    except (LbnlError, pq.ParquetError) as e:
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
