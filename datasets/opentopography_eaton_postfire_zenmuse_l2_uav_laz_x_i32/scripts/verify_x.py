#!/usr/bin/env python3
"""Verify: independently re-derive every X-code sample and check the index.

Independent of build_x.py / lazprefix.py: for each pinned survey it rebuilds a
SPARSE copy of the original LAZ file in a temporary directory (prefix bytes at
offset 0, chunk-table tail at table_offset, apparent size = the pinned source
file size; the gap is a hole, no disk blocks), then lets the repository
decoder handle it as a normal file: laszip.read_header() (real file size),
laszip.read_chunk_table() (the decoder's own chunk-table reader, which also
follows the stored table pointer), and laszip.iter_chunks(max_points=500000),
which checks that every complete chunk consumes exactly its table byte size.
X is extracted with struct.iter_unpack('<i30x') per record (build uses
byte-lane slicing). Checks:
  * the same point-order rule as build, re-evaluated with struct: surveys
    whose prefix holds no return number > 1 must have no sample and no index
    row; every other survey must have one;
  * every stored sample equals the re-derived values byte for byte;
  * every code satisfies x_min <= code*0.0001 + x_offset <= x_max (header
    bounds, half a scale step slack) -- field identity check;
  * each sample non-constant, >= 64 distinct values, no value above 50 %;
  * index rows: required fields, type fields, size = 4 * count, sha256 and
    min/max computed on the stored int32, X offset/scale, source URL;
  * no stray sample files; manifest sample_count / total_size_bytes equal the
    realized output; floors and the 1 GB cap.
"""
import argparse
import hashlib
import json
import multiprocessing
import os
import struct
import sys
import tempfile
import tomllib

DATASET_ID = "opentopography_eaton_postfire_zenmuse_l2_uav_laz_x_i32"
SERIES_ID = "eaton_uav_lidar_x_code_i32"
RLEN = 34
SCALE = 0.0001
N_CHUNKS = 10
NPTS = 500000
XREC = struct.Struct("<i30x")
FLAGS = struct.Struct("<14xB19x")
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def check_survey(job):
    row, pre, tl, sample_path, laz_dir, tmp_root = job
    sys.path.insert(0, laz_dir)
    import laszip  # repository decoder
    size = int(row["size_bytes"])
    table_offset = int(row["table_offset"])
    with tempfile.TemporaryDirectory(dir=tmp_root) as td:
        sparse = os.path.join(td, row["survey"])
        with open(sparse, "wb") as out:
            out.write(open(pre, "rb").read())
            out.seek(table_offset)
            out.write(open(tl, "rb").read())
            out.truncate(size)
        if os.path.getsize(sparse) != size:
            raise RuntimeError(f"{sparse}: sparse reconstruction has the wrong size")
        hdr = laszip.read_header(sparse)
        if (hdr["version"], hdr["point_format"], hdr["point_record_length"]) != ("1.3", 3, RLEN):
            raise RuntimeError(f"{pre}: unexpected layout")
        if hdr["point_count"] != int(row["point_count"]) or hdr["scale"][0] != SCALE:
            raise RuntimeError(f"{pre}: point count / scale not as pinned")
        x_offset, x_min, x_max = hdr["offset"][0], hdr["min"][0], hdr["max"][0]
        if (repr(x_offset), repr(x_min), repr(x_max)) != (row["x_offset"], row["x_min"], row["x_max"]):
            raise RuntimeError(f"{pre}: X offset/bounds not as pinned")
        with open(sparse, "rb") as fh:
            table = laszip.read_chunk_table(fh, hdr)
        if table["table_offset"] != table_offset or not table["entries"]:
            raise RuntimeError(f"{pre}: chunk table not found at {table_offset} ({table['note']})")
        first = [nb for _c, nb in table["entries"][:N_CHUNKS]]
        if ",".join(map(str, first)) != row["chunk_bytes"] or \
                hdr["offset_to_point_data"] + 8 + sum(first) != int(row["prefix_bytes"]):
            raise RuntimeError(f"{pre}: chunk sizes / prefix end differ from pinned")
        vals = []
        max_return = 0
        for _i, n, recs in laszip.iter_chunks(sparse, max_points=NPTS, header=hdr):
            if n != 50000:
                raise RuntimeError(f"{pre}: chunk of {n} points")
            recs = bytes(recs[: n * RLEN])
            vals.extend(v for (v,) in XREC.iter_unpack(recs))
            max_return = max(max_return, max(f & 7 for (f,) in FLAGS.iter_unpack(recs)))
    if len(vals) != NPTS:
        raise RuntimeError(f"{pre}: decoded {len(vals)} points")
    if max_return <= 1:
        if os.path.exists(sample_path):
            raise RuntimeError(f"{sample_path}: excluded survey (return-major order) has a sample")
        return {"survey": row["survey"], "excluded": True}
    expect = struct.pack(f"<{len(vals)}i", *vals)
    got = open(sample_path, "rb").read()
    if got != expect:
        raise RuntimeError(f"{sample_path}: differs from the re-derived X codes")
    lo_code = (x_min - SCALE / 2 - x_offset) / SCALE
    hi_code = (x_max + SCALE / 2 - x_offset) / SCALE
    vmin, vmax = min(vals), max(vals)
    if vmin < lo_code or vmax > hi_code:
        raise RuntimeError(f"{pre}: codes {vmin}..{vmax} map outside header X {x_min}..{x_max}")
    hist = {}
    for v in vals:
        hist[v] = hist.get(v, 0) + 1
    top = max(hist.values())
    if len(hist) < 64 or top > 0.5 * len(vals):
        raise RuntimeError(f"{sample_path}: degenerate (distinct={len(hist)} top={top})")
    return {"survey": row["survey"], "excluded": False, "values": len(vals),
            "sha256": hashlib.sha256(got).hexdigest(), "min": vmin, "max": vmax,
            "distinct": len(hist), "top_share": top / len(vals), "x_offset": x_offset}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--laz-dir", required=True)
    ap.add_argument("--jobs", type=int, default=0)
    a = ap.parse_args()
    laz_dir = os.path.abspath(a.laz_dir)
    root = a.data_root
    lines = open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    surveys = [dict(zip(cols, l.split("\t"))) for l in lines[1:]]
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(index_path, encoding="utf-8") if l.strip()]
    by_survey = {}
    for row in rows:
        for k in INDEX_KEYS:
            if k not in row:
                raise SystemExit(f"index row lacks {k}: {row}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            raise SystemExit(f"index row has wrong type fields: {row}")
        if row["sample_size_bytes"] != 4 * row["value_count"] or row["value_count"] != NPTS:
            raise SystemExit(f"size/count mismatch: {row}")
        if row["source_survey"] in by_survey:
            raise SystemExit(f"duplicate index row for {row['source_survey']}")
        by_survey[row["source_survey"]] = row
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    dl = os.path.join(root, "downloads", DATASET_ID)
    tmp_root = tempfile.gettempdir()
    jobs = []
    for s in surveys:
        name = s["survey"][: -len(".laz")] + ".bin"
        pre = os.path.join(dl, "prefixes", s["survey"])
        tl = os.path.join(dl, "tails", s["survey"])
        if os.path.getsize(pre) != int(s["prefix_bytes"]) or os.path.getsize(tl) != int(s["tail_bytes"]):
            raise SystemExit(f"{s['survey']}: downloaded prefix/tail size differs from pinned")
        jobs.append((s, pre, tl, os.path.join(sdir, name), laz_dir, tmp_root))
    n_jobs = a.jobs or min(16, os.cpu_count() or 1)
    with multiprocessing.Pool(n_jobs) as pool:
        results = pool.map(check_survey, jobs, chunksize=1)
    expected_files = set()
    total_values = 0
    n_excluded = 0
    for s, res in zip(surveys, results):
        row = by_survey.get(s["survey"])
        if res["excluded"]:
            n_excluded += 1
            if row is not None:
                raise SystemExit(f"{s['survey']}: excluded survey has an index row")
            print(f"excluded {s['survey']} (return-major order)", flush=True)
            continue
        if row is None:
            raise SystemExit(f"{s['survey']}: no index row")
        name = s["survey"][: -len(".laz")] + ".bin"
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name}" or row["source_url"] != s["url"]:
            raise SystemExit(f"{s['survey']}: index path/url mismatch")
        if (res["sha256"], res["min"], res["max"]) != (row["sha256"], row["min_value"], row["max_value"]):
            raise SystemExit(f"{s['survey']}: sha256/min/max differ from index")
        if row["x_offset"] != res["x_offset"] or row["x_scale"] != SCALE:
            raise SystemExit(f"{s['survey']}: index X offset/scale differ")
        expected_files.add(name)
        total_values += res["values"]
        print(f"ok {s['survey']} values={res['values']} codes={res['min']}..{res['max']} "
              f"distinct={res['distinct']} top_share={res['top_share']:.6f}", flush=True)
    if len(expected_files) != len(rows):
        raise SystemExit(f"index has {len(rows)} rows, {len(expected_files)} surveys kept")
    stray = set(os.listdir(sdir)) - expected_files
    if stray:
        raise SystemExit(f"stray sample files: {sorted(stray)[:5]}")
    total_bytes = 4 * total_values
    if total_values < 10_000 or len(rows) < 5 or total_bytes > 1_000_000_000:
        raise SystemExit(f"floor/cap violated: values={total_values} samples={len(rows)}")
    manifest = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest lacks the primary series")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/"
                         f"{series[0]['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    print(f"verified samples={len(rows)} excluded={n_excluded} values={total_values} bytes={total_bytes}")


if __name__ == "__main__":
    main()
