"""ZTF DR24 lightcurve epochs (hmjd) samples.

Subcommands (pure standard library; no network access):
  plan    <resources.tsv> <downloads> <tag>   print the hmjd chunk range of one file
  check   <resources.tsv> <downloads> <tag>   decode and validate one downloaded file
  build   --resources --downloads --data-root --index --stats --manifest
  verify  --resources --downloads --data-root --index --stats --manifest

One sample = one ZTF DR24 lightcurve Parquet file (one field / CCD / quadrant
/ filter): the hmjd value of every epoch of every lightcurve in the file, in
stored order (lightcurve by lightcurve, epochs in published order), as
little-endian IEEE-754 float64 exactly as stored.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ztfpq  # noqa: E402

DATASET_ID = "irsa_ztf_dr24_lightcurve_hmjd_epoch_f64"
SERIES_ID = "hmjd"
COLUMN = "hmjd.list.item"
MAX_DEF, MAX_REP = 3, 1
LITTLE = sys.byteorder == "little"
MIN_VALUES = 10_000
MIN_DISTINCT = 10
HMJD_MIN, HMJD_MAX = 58000.0, 61500.0
NAME_RE = re.compile(r"^[01]/field(\d{6})/(ztf_(\d{6})_(z[gri])_c(\d\d)_q([1-4]))_dr24\.parquet$")


class RecipeError(RuntimeError):
    pass


def load_resources(path):
    rows = []
    with open(path) as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            if len(f) != 13:
                raise RecipeError(f"resources.tsv: bad line {line[:80]!r}")
            m = NAME_RE.match(f[0])
            if not m or m.group(1) != m.group(3):
                raise RecipeError(f"resources.tsv: unexpected path {f[0]!r}")
            rows.append(
                {
                    "path": f[0],
                    "tag": m.group(2),
                    "field": int(m.group(3)),
                    "filter": m.group(4),
                    "ccd": int(m.group(5)),
                    "quadrant": int(m.group(6)),
                    "size": int(f[1]),
                    "etag": f[2],
                    "md5": f[3],
                    "footer_len": int(f[4]),
                    "footer_sha256": f[5],
                    "num_rows": int(f[6]),
                    "chunk_start": int(f[7]),
                    "chunk_len": int(f[8]),
                    "chunk_uncompressed": int(f[9]),
                    "num_values": int(f[10]),
                    "stat_min": float(f[11]),
                    "stat_max": float(f[12]),
                }
            )
    if len({r["tag"] for r in rows}) != len(rows):
        raise RecipeError("resources.tsv: duplicate files")
    return rows


def resource_for(resources, tag):
    for r in resources:
        if r["tag"] == tag:
            return r
    raise RecipeError(f"{tag} not in resources.tsv")


def file_dir(downloads, res):
    return os.path.join(downloads, res["tag"])


def read_meta(res, downloads):
    """Validate the footer of one file; return the hmjd chunk info and footer statistics."""
    path = os.path.join(file_dir(downloads, res), "footer.bin")
    with open(path, "rb") as fh:
        tail = fh.read()
    if len(tail) != res["footer_len"] + 8:
        raise RecipeError(f"{res['tag']}: footer.bin has {len(tail)} bytes, expected {res['footer_len'] + 8}")
    if hashlib.sha256(tail).hexdigest() != res["footer_sha256"]:
        raise RecipeError(f"{res['tag']}: footer sha256 mismatch")
    meta = ztfpq.read_footer(tail)
    leaf = ztfpq.schema_leaves(meta).get(COLUMN)
    if not leaf or (leaf["type"], leaf["max_def"], leaf["max_rep"]) != (ztfpq.DOUBLE, MAX_DEF, MAX_REP):
        raise RecipeError(f"{res['tag']}: {COLUMN} is not an optional list<optional double> leaf: {leaf}")
    if meta[3] != res["num_rows"] or len(meta[4]) != 1:
        raise RecipeError(f"{res['tag']}: footer num_rows/row groups differ from the pin")
    nrows, info, st = ztfpq.row_group_chunk(meta, 0, COLUMN)
    if nrows != res["num_rows"] or info["num_values"] != res["num_values"]:
        raise RecipeError(f"{res['tag']}: row group / chunk value count mismatch")
    if info["codec"] != 1:
        raise RecipeError(f"{res['tag']}: codec {info['codec']} is not SNAPPY")
    if (info["start"], info["length"], info["uncompressed"]) != (
        res["chunk_start"], res["chunk_len"], res["chunk_uncompressed"]
    ):
        raise RecipeError(f"{res['tag']}: hmjd chunk layout differs from the pin")
    if info["start"] < 4 or info["start"] + info["length"] > res["size"] - 8 - res["footer_len"]:
        raise RecipeError(f"{res['tag']}: hmjd chunk outside the data region")
    if not st or "min" not in st or (st["min"], st["max"]) != (res["stat_min"], res["stat_max"]):
        raise RecipeError(f"{res['tag']}: footer statistics differ from the pin")
    return info, st


def decode_file(res, downloads, page_stats=None):
    """Decode the hmjd chunk; return (reps, defs, values array('d'), footer stats)."""
    info, fstats = read_meta(res, downloads)
    path = os.path.join(file_dir(downloads, res), "hmjd.chunk.bin")
    with open(path, "rb") as fh:
        buf = fh.read()
    if len(buf) != info["length"]:
        raise RecipeError(f"{path}: {len(buf)} bytes != total_compressed_size {info['length']}")
    reps, defs, vals = ztfpq.decode_double_chunk(buf, info, MAX_DEF, MAX_REP, page_stats)
    if len(reps) != res["num_values"] or reps.count(0) != res["num_rows"]:
        raise RecipeError(f"{res['tag']}: {reps.count(0)} lightcurves (rep level 0) != footer num_rows {res['num_rows']}")
    return reps, defs, vals, fstats


def on_lattice(v):
    return float("%.5f" % v) == v


def check_values(tag, vals, fstats):
    """Shared value checks (finite, HMJD range, 1e-5-day lattice, footer min/max)."""
    bad = sum(1 for v in vals if not math.isfinite(v))
    if bad:
        raise RecipeError(f"{tag}: {bad} non-finite hmjd values")
    vmin, vmax = min(vals), max(vals)
    if vmin < HMJD_MIN or vmax > HMJD_MAX:
        raise RecipeError(f"{tag}: hmjd outside [{HMJD_MIN}, {HMJD_MAX}]: {vmin}..{vmax}")
    if (vmin, vmax) != (fstats["min"], fstats["max"]):
        raise RecipeError(f"{tag}: decoded min/max {vmin}/{vmax} != footer statistics {fstats['min']}/{fstats['max']}")
    off = sum(1 for v in vals if not on_lattice(v))
    if off:
        raise RecipeError(f"{tag}: {off} hmjd values are not on the 1e-5-day lattice")
    return vmin, vmax


def extract(res, downloads):
    """Missing-value policy and validation for one file. Returns (values, stats)."""
    page_stats = {}
    reps, defs, vals, fstats = decode_file(res, downloads, page_stats)
    counts = [defs.count(k) for k in range(MAX_DEF + 1)]
    if counts[MAX_DEF] != len(vals):
        raise RecipeError(f"{res['tag']}: present levels {counts[MAX_DEF]} != decoded values {len(vals)}")
    vmin, vmax = check_values(res["tag"], vals, fstats)
    distinct = len(set(vals))
    if len(vals) < MIN_VALUES or distinct < MIN_DISTINCT:
        raise RecipeError(f"{res['tag']}: degenerate sample ({len(vals)} values, {distinct} distinct)")
    decreases = 0
    prev = None
    vi = 0
    for r, d in zip(reps, defs):
        if r == 0:
            prev = None
        if d == MAX_DEF:
            v = vals[vi]
            vi += 1
            if prev is not None and v < prev:
                decreases += 1
            prev = v
    stats = {
        "sample": res["tag"],
        "field": res["field"],
        "filter": res["filter"],
        "ccd": res["ccd"],
        "quadrant": res["quadrant"],
        "lightcurves": res["num_rows"],
        "level_slots": len(defs),
        "kept": len(vals),
        "null_lists_dropped": counts[0],
        "empty_lists_dropped": counts[1],
        "null_items_dropped": counts[2],
        "distinct_values": distinct,
        "within_lightcurve_decreases": decreases,
        "min": vmin,
        "max": vmax,
        "page_stats": page_stats,
    }
    return vals, stats


def to_bytes(values):
    a = array("d", values)
    if not LITTLE:
        a.byteswap()
    return a.tobytes()


def sample_rel(res):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{res['tag']}.bin"


def index_row(res, nbytes, count, vmin, vmax, sha):
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(res),
        "numeric_kind": "float",
        "float_format": "ieee754",
        "bit_width": 64,
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": nbytes,
        "value_count": count,
        "role": "primary",
        "natural_record": f"ZTF DR24 lightcurve file {res['path']}",
        "min": vmin,
        "max": vmax,
        "sha256": sha,
    }


def manifest_series(manifest_path):
    import tomllib

    with open(manifest_path, "rb") as fh:
        man = tomllib.load(fh)
    for s in man["series"]:
        if s["id"] == SERIES_ID:
            return s
    raise RecipeError("manifest lacks the primary series")


# --------------------------------------------------------------- commands ----


def cmd_plan(args):
    res = resource_for(load_resources(args.resources), args.tag)
    info, _ = read_meta(res, args.downloads)
    print(f"{info['start']}\t{info['start'] + info['length'] - 1}\t{info['length']}")


def cmd_check(args):
    res = resource_for(load_resources(args.resources), args.tag)
    vals, st = extract(res, args.downloads)
    print(
        f"check=ok {st['sample']} lightcurves={st['lightcurves']} kept={st['kept']} distinct={st['distinct_values']} "
        f"min={st['min']!r} max={st['max']!r}"
    )


def cmd_build(args):
    resources = load_resources(args.resources)
    out_dir = os.path.join(args.data_root, f"samples/{DATASET_ID}/{SERIES_ID}")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    keep = {f"{r['tag']}.bin" for r in resources}
    for name in os.listdir(out_dir):
        if name not in keep:
            os.remove(os.path.join(out_dir, name))
    rows, per_file = [], []
    for res in resources:
        vals, st = extract(res, args.downloads)
        data = to_bytes(vals)
        path = os.path.join(args.data_root, sample_rel(res))
        with open(path + ".tmp", "wb") as fh:
            fh.write(data)
        os.replace(path + ".tmp", path)
        stored = array("d")
        stored.frombytes(data)
        if not LITTLE:
            stored.byteswap()
        rows.append(index_row(res, len(data), len(stored), min(stored), max(stored), hashlib.sha256(data).hexdigest()))
        per_file.append(st)
        print(
            f"sample {st['sample']} lightcurves={st['lightcurves']} kept={st['kept']} distinct={st['distinct_values']} "
            f"dropped(null_list/empty/null_item)={st['null_lists_dropped']}/{st['empty_lists_dropped']}/{st['null_items_dropped']} "
            f"decreases={st['within_lightcurve_decreases']} min={st['min']!r} max={st['max']!r} pages={st['page_stats']}",
            flush=True,
        )
    with open(args.index + ".tmp", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    total_vals = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "values": total_vals,
        "bytes": total_bytes,
        "lightcurves": sum(s["lightcurves"] for s in per_file),
        "dropped_levels": sum(s["level_slots"] - s["kept"] for s in per_file),
        "within_lightcurve_decreases": sum(s["within_lightcurve_decreases"] for s in per_file),
        "filters": {f: sum(1 for s in per_file if s["filter"] == f) for f in ("zg", "zr", "zi")},
        "per_file": per_file,
    }
    with open(args.stats, "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    ms = manifest_series(args.manifest)
    print(
        f"build_summary samples={len(rows)} values={total_vals} bytes={total_bytes} lightcurves={summary['lightcurves']} "
        f"dropped_levels={summary['dropped_levels']} decreases={summary['within_lightcurve_decreases']} filters={summary['filters']}"
    )
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total_bytes:
        print(
            f"WARNING manifest sample_count/total_size_bytes ({ms['sample_count']}/{ms['total_size_bytes']}) "
            f"differ from realized ({len(rows)}/{total_bytes})"
        )


def assemble(reps, defs, vals):
    """Independent Dremel record assembly: list of lightcurves (None for a null
    list, [] for an empty list, None items for null elements)."""
    lcs = []
    it = iter(vals)
    for r, d in zip(reps, defs):
        if r == 0:
            if d == 0:
                lcs.append(None)
                continue
            lcs.append([])
            if d == 1:
                continue
        elif lcs[-1] is None or d < 2:
            raise RecipeError("continuation level inside a null or empty list")
        lcs[-1].append(next(it) if d == MAX_DEF else None)
    if next(it, None) is not None:
        raise RecipeError("more values than present definition levels")
    return lcs


def cmd_verify(args):
    """Independent re-derivation from the local chunks: the lightcurves are
    re-assembled from their repetition/definition levels, their present epochs
    flattened in order and compared byte for byte with the stored sample, and
    the stored values are re-checked against the Parquet writer's footer
    statistics, the HMJD range and the 1e-5-day lattice."""
    resources = load_resources(args.resources)
    with open(args.index) as fh:
        idx = [json.loads(line) for line in fh if line.strip()]
    if [r["sample_path"] for r in idx] != [sample_rel(r) for r in resources]:
        raise RecipeError("index rows do not match resources.tsv files")
    out_dir = os.path.join(args.data_root, f"samples/{DATASET_ID}/{SERIES_ID}")
    extra = set(os.listdir(out_dir)) - {f"{r['tag']}.bin" for r in resources}
    if extra:
        raise RecipeError(f"stray files in sample dir: {sorted(extra)[:5]}")
    total_vals = total_bytes = 0
    counts = []
    digests = set()
    for res, row in zip(resources, idx):
        reps, defs, vals, fstats = decode_file(res, args.downloads)
        lcs = assemble(reps, defs, vals)
        if len(lcs) != res["num_rows"]:
            raise RecipeError(f"{res['tag']}: assembled {len(lcs)} lightcurves != {res['num_rows']}")
        expect = array("d", [v for lc in lcs if lc for v in lc if v is not None])
        path = os.path.join(args.data_root, row["sample_path"])
        with open(path, "rb") as fh:
            data = fh.read()
        if data != to_bytes(expect):
            raise RecipeError(f"{path}: bytes differ from re-derived values")
        stored = array("d")
        stored.frombytes(data)
        if not LITTLE:
            stored.byteswap()
        vmin, vmax = check_values(res["tag"], stored, fstats)
        sha = hashlib.sha256(data).hexdigest()
        checks = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "float",
            "float_format": "ieee754",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "value_count": len(stored),
            "min": vmin,
            "max": vmax,
            "sha256": sha,
        }
        for k, v in checks.items():
            if row.get(k) != v:
                raise RecipeError(f"{path}: index field {k}={row.get(k)!r} != {v!r}")
        if sha in digests:
            raise RecipeError(f"{path}: duplicate sample content")
        digests.add(sha)
        distinct = len(set(stored))
        if vmin == vmax or distinct < MIN_DISTINCT or len(stored) < MIN_VALUES:
            raise RecipeError(f"{path}: degenerate sample ({len(stored)} values, {distinct} distinct)")
        total_vals += len(stored)
        total_bytes += len(data)
        counts.append(len(stored))
        print(f"verified {res['tag']} lightcurves={len(lcs)} values={len(stored)} distinct={distinct} min={vmin!r} max={vmax!r}", flush=True)
    ms = manifest_series(args.manifest)
    if ms["sample_count"] != len(idx) or ms["total_size_bytes"] != total_bytes:
        raise RecipeError(
            f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
            f"!= realized {len(idx)}/{total_bytes}"
        )
    if total_bytes > 1_000_000_000:
        raise RecipeError("primary output exceeds 1,000,000,000 bytes")
    counts.sort()
    median = counts[len(counts) // 2]
    if total_vals < 10_000 or median < 1000:
        raise RecipeError("below acceptance floor")
    print(f"verify_summary samples={len(idx)} values={total_vals} bytes={total_bytes} median_values={median}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "check"):
        p = sub.add_parser(name)
        p.add_argument("resources")
        p.add_argument("downloads")
        p.add_argument("tag")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for opt in ("--resources", "--downloads", "--data-root", "--index", "--stats", "--manifest"):
            p.add_argument(opt, required=True)
    args = ap.parse_args()
    try:
        {"plan": cmd_plan, "check": cmd_check, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except (RecipeError, ztfpq.ParquetError) as exc:
        raise SystemExit(f"ERROR: {exc}")


if __name__ == "__main__":
    main()
