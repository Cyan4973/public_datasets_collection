"""NEOWISE-R single-exposure W1 profile-fit flux (w1flux) samples.

Subcommands (pure standard library; no network access):
  plan    <resources.tsv> <downloads> <year> <pixel>   print the w1flux chunk range of one file
  check   <resources.tsv> <downloads> <year> <pixel>   decode and validate one downloaded file
  build   --resources --downloads --data-root --index --stats --manifest
  verify  --resources --downloads --data-root --index --stats --manifest

One sample = one leaf Parquet file (one HEALPix order-5 pixel x one survey
year) of the IRSA NEOWISE-R Single-exposure (L1b) Source Table: the w1flux
value of every row with a non-null w1flux, in published row order, as
little-endian IEEE-754 float64 exactly as stored in the Parquet file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import neopq  # noqa: E402

DATASET_ID = "irsa_neowiser_single_exposure_w1_profile_flux_f64"
SERIES_ID = "w1flux"
COLUMN = "w1flux"
LITTLE = sys.byteorder == "little"
MIN_VALUES = 100_000
MIN_DISTINCT = 10_000


class RecipeError(RuntimeError):
    pass


def load_resources(path):
    rows = []
    with open(path) as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            if len(f) != 12:
                raise RecipeError(f"resources.tsv: bad line {line[:80]!r}")
            rows.append(
                {
                    "year": int(f[0]),
                    "pixel": int(f[1]),
                    "key": f[2],
                    "size": int(f[3]),
                    "etag": f[4],
                    "footer_len": int(f[5]),
                    "footer_sha256": f[6],
                    "num_rows": int(f[7]),
                    "chunk_start": int(f[8]),
                    "chunk_len": int(f[9]),
                    "chunk_uncompressed": int(f[10]),
                    "null_count": int(f[11]),
                }
            )
    return rows


def tag(res):
    return f"year{res['year']:02d}_k5_{res['pixel']:05d}"


def resource_for(resources, year, pixel):
    for r in resources:
        if r["year"] == int(year) and r["pixel"] == int(pixel):
            return r
    raise RecipeError(f"year {year} pixel {pixel} not in resources.tsv")


def file_dir(downloads, res):
    return os.path.join(downloads, tag(res))


def read_meta(res, downloads):
    """Validate the footer of one file; return (meta, chunk info, footer statistics)."""
    path = os.path.join(file_dir(downloads, res), "footer.bin")
    with open(path, "rb") as fh:
        tail = fh.read()
    if len(tail) != res["footer_len"] + 8:
        raise RecipeError(f"{tag(res)}: footer.bin has {len(tail)} bytes, expected {res['footer_len'] + 8}")
    if hashlib.sha256(tail).hexdigest() != res["footer_sha256"]:
        raise RecipeError(f"{tag(res)}: footer sha256 mismatch")
    meta = neopq.read_footer(tail)
    if neopq.schema_leaves(meta).get(COLUMN) != (neopq.DOUBLE, 1):
        raise RecipeError(f"{tag(res)}: {COLUMN} is not an optional DOUBLE column")
    if meta[3] != res["num_rows"]:
        raise RecipeError(f"{tag(res)}: footer num_rows {meta[3]} != pinned {res['num_rows']}")
    rgs = neopq.column_chunks(meta, [COLUMN])
    if len(rgs) != 1:
        raise RecipeError(f"{tag(res)}: {len(rgs)} row groups, expected 1")
    nrows, cols = rgs[0]
    info = cols[COLUMN]
    if nrows != res["num_rows"] or info["num_values"] != nrows:
        raise RecipeError(f"{tag(res)}: row group / chunk value count mismatch")
    if info["codec"] != 1:
        raise RecipeError(f"{tag(res)}: codec {info['codec']} is not SNAPPY")
    if (info["start"], info["length"], info["uncompressed"]) != (
        res["chunk_start"], res["chunk_len"], res["chunk_uncompressed"]
    ):
        raise RecipeError(f"{tag(res)}: w1flux chunk layout differs from the pin")
    if info["start"] < 4 or info["start"] + info["length"] > res["size"] - 8 - res["footer_len"]:
        raise RecipeError(f"{tag(res)}: w1flux chunk outside the data region")
    stats = neopq.column_statistics(meta, COLUMN)
    if stats["null_count"] != res["null_count"]:
        raise RecipeError(f"{tag(res)}: footer null_count {stats['null_count']} != pinned {res['null_count']}")
    return meta, info, stats


def decode_file(res, downloads, page_stats=None):
    """Decode the w1flux chunk; return (defs, values array('d'), footer stats)."""
    _, info, fstats = read_meta(res, downloads)
    path = os.path.join(file_dir(downloads, res), "w1flux.chunk.bin")
    with open(path, "rb") as fh:
        buf = fh.read()
    if len(buf) != info["length"]:
        raise RecipeError(f"{path}: {len(buf)} bytes != total_compressed_size {info['length']}")
    defs, vals = neopq.decode_double_chunk(buf, info, 1, page_stats)
    if len(defs) != res["num_rows"]:
        raise RecipeError(f"{tag(res)}: decoded {len(defs)} rows != {res['num_rows']}")
    return defs, vals, fstats


def extract(res, downloads):
    """Missing-value policy and validation for one file. Returns (values, stats)."""
    page_stats = {}
    defs, vals, fstats = decode_file(res, downloads, page_stats)
    nulls = len(defs) - len(vals)
    if nulls != fstats["null_count"]:
        raise RecipeError(f"{tag(res)}: {nulls} decoded nulls != footer null_count {fstats['null_count']}")
    bad = sum(1 for v in vals if not math.isfinite(v))
    if bad:
        raise RecipeError(f"{tag(res)}: {bad} non-finite w1flux values")
    vmin, vmax = min(vals), max(vals)
    if (vmin, vmax) != (fstats["min"], fstats["max"]):
        raise RecipeError(f"{tag(res)}: decoded min/max {vmin}/{vmax} != footer statistics {fstats['min']}/{fstats['max']}")
    distinct = len(set(vals))
    if len(vals) < MIN_VALUES or distinct < MIN_DISTINCT:
        raise RecipeError(f"{tag(res)}: degenerate sample ({len(vals)} values, {distinct} distinct)")
    round5 = sum(1 for v in vals if float(f"{v:.5g}") == v)
    stats = {
        "sample": tag(res),
        "year": res["year"],
        "pixel": res["pixel"],
        "rows": len(defs),
        "kept": len(vals),
        "null_w1flux_dropped": nulls,
        "distinct_values": distinct,
        "negative_values": sum(1 for v in vals if v < 0),
        "zero_values": sum(1 for v in vals if v == 0),
        "five_sig_digit_exact_fraction": round(round5 / len(vals), 6),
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
    return f"samples/{DATASET_ID}/{SERIES_ID}/{tag(res)}.bin"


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
        "natural_record": f"neowiser year{res['year']} healpix_k5={res['pixel']} part0.snappy.parquet",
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
    res = resource_for(load_resources(args.resources), args.year, args.pixel)
    _, info, _ = read_meta(res, args.downloads)
    print(f"{info['start']}\t{info['start'] + info['length'] - 1}\t{info['length']}")


def cmd_check(args):
    res = resource_for(load_resources(args.resources), args.year, args.pixel)
    vals, st = extract(res, args.downloads)
    print(
        f"check=ok {st['sample']} rows={st['rows']} kept={st['kept']} nulls={st['null_w1flux_dropped']} "
        f"distinct={st['distinct_values']} min={st['min']!r} max={st['max']!r}"
    )


def cmd_build(args):
    resources = load_resources(args.resources)
    out_dir = os.path.join(args.data_root, f"samples/{DATASET_ID}/{SERIES_ID}")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    keep = {f"{tag(r)}.bin" for r in resources}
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
            f"sample {st['sample']} rows={st['rows']} kept={st['kept']} nulls={st['null_w1flux_dropped']} "
            f"distinct={st['distinct_values']} neg={st['negative_values']} sig5={st['five_sig_digit_exact_fraction']} "
            f"min={st['min']!r} max={st['max']!r} pages={st['page_stats']}",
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
        "rows_scanned": sum(s["rows"] for s in per_file),
        "null_w1flux_dropped": sum(s["null_w1flux_dropped"] for s in per_file),
        "per_file": per_file,
    }
    with open(args.stats, "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    ms = manifest_series(args.manifest)
    print(
        f"build_summary samples={len(rows)} values={total_vals} bytes={total_bytes} "
        f"rows_scanned={summary['rows_scanned']} nulls_dropped={summary['null_w1flux_dropped']}"
    )
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total_bytes:
        print(
            f"WARNING manifest sample_count/total_size_bytes ({ms['sample_count']}/{ms['total_size_bytes']}) "
            f"differ from realized ({len(rows)}/{total_bytes})"
        )


def cmd_verify(args):
    """Independent re-derivation from the local chunks: rows are expanded with
    their definition levels and the non-null ones re-selected, the result is
    compared byte for byte with the stored sample, and the stored values are
    checked against the Parquet writer's own footer statistics (null_count,
    min_value, max_value)."""
    resources = load_resources(args.resources)
    with open(args.index) as fh:
        idx = [json.loads(line) for line in fh if line.strip()]
    if [r["sample_path"] for r in idx] != [sample_rel(r) for r in resources]:
        raise RecipeError("index rows do not match resources.tsv files")
    out_dir = os.path.join(args.data_root, f"samples/{DATASET_ID}/{SERIES_ID}")
    extra = set(os.listdir(out_dir)) - {f"{tag(r)}.bin" for r in resources}
    if extra:
        raise RecipeError(f"stray files in sample dir: {sorted(extra)[:5]}")
    total_vals = total_bytes = 0
    counts = []
    digests = set()
    for res, row in zip(resources, idx):
        defs, vals, fstats = decode_file(res, args.downloads)
        it = iter(vals)
        expanded = [next(it) if d else None for d in defs]
        if next(it, None) is not None:
            raise RecipeError(f"{tag(res)}: more values than present definition levels")
        expect = array("d", [v for v in expanded if v is not None])
        nulls = sum(1 for v in expanded if v is None)
        if nulls != fstats["null_count"] or nulls != res["null_count"]:
            raise RecipeError(f"{tag(res)}: {nulls} nulls != footer/pinned null_count")
        path = os.path.join(args.data_root, row["sample_path"])
        with open(path, "rb") as fh:
            data = fh.read()
        if data != to_bytes(expect):
            raise RecipeError(f"{path}: bytes differ from re-derived values")
        stored = array("d")
        stored.frombytes(data)
        if not LITTLE:
            stored.byteswap()
        if any(not math.isfinite(v) for v in stored):
            raise RecipeError(f"{path}: non-finite value")
        vmin, vmax = min(stored), max(stored)
        if (vmin, vmax) != (fstats["min"], fstats["max"]):
            raise RecipeError(f"{path}: min/max differ from footer statistics")
        if len(stored) + nulls != res["num_rows"]:
            raise RecipeError(f"{path}: value count + nulls != pinned num_rows")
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
        print(f"verified {tag(res)} values={len(stored)} nulls={nulls} distinct={distinct} min={vmin!r} max={vmax!r}", flush=True)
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
        p.add_argument("year")
        p.add_argument("pixel")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for opt in ("--resources", "--downloads", "--data-root", "--index", "--stats", "--manifest"):
            p.add_argument(opt, required=True)
    args = ap.parse_args()
    try:
        {"plan": cmd_plan, "check": cmd_check, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except (RecipeError, neopq.ParquetError) as exc:
        raise SystemExit(f"ERROR: {exc}")


if __name__ == "__main__":
    main()
