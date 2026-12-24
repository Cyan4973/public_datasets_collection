#!/usr/bin/env python3
"""Verify: independently re-derive every X-code sample and check the index.

Independent of build_x.py / lazprefix.py: for each pinned file it rebuilds a
SPARSE copy of the original LAZ file in a temporary directory (prefix bytes at
offset 0, chunk table at table_offset, apparent size = the pinned source file
size; the gaps are holes, no disk blocks), then lets the repository decoder
handle it as a normal file: laszip.read_header() (real file size),
laszip.read_chunk_table() (the decoder's own chunk-table reader, which also
follows the stored table pointer), and laszip.iter_chunks(max_points=2e6),
which checks that every complete chunk consumes exactly its table byte size.
X is extracted with struct.iter_unpack('<i{rlen-4}x') per record (build uses
byte-lane slicing). Checks:
  * header: generating_software starts with 'ERDAS IMAGINE', X/Y scale 0.001,
    pinned LAS version / PDRF / record length / point count / X offset and
    bounds; the series is chosen from the header LAS version (1.3 / 1.2);
  * every stored sample equals the re-derived values byte for byte;
  * every code satisfies x_min <= code*0.001 + x_offset <= x_max (header
    bounds, half a scale step slack) -- field identity check;
  * each sample non-constant, >= 64 distinct values, no value above 50 %,
    not sorted (share of non-decreasing X steps within [0.01, 0.99]);
  * index rows: required fields, type fields, size = 4 * count, sha256 and
    min/max computed on the stored int32, X offset/scale, source URL;
  * no stray sample files; per-series manifest sample_count /
    total_size_bytes equal the realized output; floors and the 1 GB cap.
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

DATASET_ID = "opentopography_satellite_stereo_erdas_lps_laz_x_i32"
SERIES_BY_VERSION = {
    "1.3": "satstereo_erdas_las13_x_code_i32",
    "1.2": "satstereo_erdas_las12_x_code_i32",
}
SCALE = 0.001
N_CHUNKS = 40
NPTS = 2_000_000
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def check_file(job):
    row, pre, tl, sdir_root, laz_dir, tmp_root = job
    sys.path.insert(0, laz_dir)
    import laszip  # repository decoder
    size = int(row["size_bytes"])
    table_offset = int(row["table_offset"])
    with tempfile.TemporaryDirectory(dir=tmp_root) as td:
        sparse = os.path.join(td, row["file"])
        with open(sparse, "wb") as out:
            out.write(open(pre, "rb").read())
            out.seek(table_offset)
            out.write(open(tl, "rb").read())
            out.truncate(size)
        if os.path.getsize(sparse) != size:
            raise RuntimeError(f"{sparse}: sparse reconstruction has the wrong size")
        hdr = laszip.read_header(sparse)
        rlen = hdr["point_record_length"]
        if not hdr["generating_software"].startswith("ERDAS IMAGINE"):
            raise RuntimeError(f"{pre}: generating_software {hdr['generating_software']!r}")
        if hdr["scale"][0] != SCALE or hdr["scale"][1] != SCALE:
            raise RuntimeError(f"{pre}: XY scale {hdr['scale']}")
        if (hdr["version"], hdr["point_format"], rlen, hdr["point_count"]) != \
                (row["las_version"], int(row["point_format"]), int(row["record_length"]),
                 int(row["point_count"])):
            raise RuntimeError(f"{pre}: LAS version / format / record length / count not as pinned")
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
        xrec = struct.Struct(f"<i{rlen - 4}x")
        vals = []
        for _i, n, recs in laszip.iter_chunks(sparse, max_points=NPTS, header=hdr):
            if n != 50000:
                raise RuntimeError(f"{pre}: chunk of {n} points")
            vals.extend(v for (v,) in xrec.iter_unpack(bytes(recs[: n * rlen])))
    if len(vals) != NPTS:
        raise RuntimeError(f"{pre}: decoded {len(vals)} points")
    series = SERIES_BY_VERSION[hdr["version"]]
    sample_path = os.path.join(sdir_root, series, row["file"].rsplit(".", 1)[0] + ".bin")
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
    nondecr = sum(1 for i in range(1, len(vals)) if vals[i] >= vals[i - 1]) / (len(vals) - 1)
    if not 0.01 <= nondecr <= 0.99:
        raise RuntimeError(f"{sample_path}: X is sorted (non-decreasing share {nondecr:.4f})")
    return {"file": row["file"], "series": series, "values": len(vals),
            "sha256": hashlib.sha256(got).hexdigest(), "min": vmin, "max": vmax,
            "distinct": len(hist), "top_share": top / len(vals), "x_offset": x_offset,
            "nondecr": nondecr}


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
    files = [dict(zip(cols, l.split("\t"))) for l in lines[1:]]
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(index_path, encoding="utf-8") if l.strip()]
    by_file = {}
    for row in rows:
        for k in INDEX_KEYS:
            if k not in row:
                raise SystemExit(f"index row lacks {k}: {row}")
        if (row["dataset_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, "int", 32, "little", 4) or \
                row["series_id"] not in SERIES_BY_VERSION.values():
            raise SystemExit(f"index row has wrong type fields: {row}")
        if row["sample_size_bytes"] != 4 * row["value_count"] or row["value_count"] != NPTS:
            raise SystemExit(f"size/count mismatch: {row}")
        if row["source_file"] in by_file:
            raise SystemExit(f"duplicate index row for {row['source_file']}")
        by_file[row["source_file"]] = row
    sroot = os.path.join(root, "samples", DATASET_ID)
    dl = os.path.join(root, "downloads", DATASET_ID)
    tmp_root = tempfile.gettempdir()
    jobs = []
    for f in files:
        pre = os.path.join(dl, "prefixes", f["file"])
        tl = os.path.join(dl, "tails", f["file"])
        if os.path.getsize(pre) != int(f["prefix_bytes"]) or os.path.getsize(tl) != int(f["tail_bytes"]):
            raise SystemExit(f"{f['file']}: downloaded prefix/tail size differs from pinned")
        jobs.append((f, pre, tl, sroot, laz_dir, tmp_root))
    n_jobs = a.jobs or min(16, os.cpu_count() or 1)
    with multiprocessing.Pool(n_jobs) as pool:
        results = pool.map(check_file, jobs, chunksize=1)
    expected = {sid: set() for sid in SERIES_BY_VERSION.values()}
    realized = {sid: [0, 0] for sid in SERIES_BY_VERSION.values()}
    for f, res in zip(files, results):
        row = by_file.get(f["file"])
        if row is None:
            raise SystemExit(f"{f['file']}: no index row")
        name = f["file"].rsplit(".", 1)[0] + ".bin"
        sid = res["series"]
        if row["series_id"] != sid or row["sample_path"] != f"samples/{DATASET_ID}/{sid}/{name}" \
                or row["source_url"] != f["url"]:
            raise SystemExit(f"{f['file']}: index series/path/url mismatch")
        if (res["sha256"], res["min"], res["max"]) != (row["sha256"], row["min_value"], row["max_value"]):
            raise SystemExit(f"{f['file']}: sha256/min/max differ from index")
        if row["x_offset"] != res["x_offset"] or row["x_scale"] != SCALE:
            raise SystemExit(f"{f['file']}: index X offset/scale differ")
        expected[sid].add(name)
        realized[sid][0] += 1
        realized[sid][1] += 4 * res["values"]
        print(f"ok {sid} {f['file']} values={res['values']} codes={res['min']}..{res['max']} "
              f"distinct={res['distinct']} top_share={res['top_share']:.6f} "
              f"x_nondecr={res['nondecr']:.4f}", flush=True)
    if sum(len(v) for v in expected.values()) != len(rows):
        raise SystemExit(f"index has {len(rows)} rows, {len(files)} files pinned")
    for sid, names in expected.items():
        stray = set(os.listdir(os.path.join(sroot, sid))) - names
        if stray:
            raise SystemExit(f"stray sample files in {sid}: {sorted(stray)[:5]}")
    if set(os.listdir(sroot)) != set(SERIES_BY_VERSION.values()):
        raise SystemExit(f"unexpected series directories: {sorted(os.listdir(sroot))}")
    total_bytes = sum(b for _n, b in realized.values())
    if total_bytes > 1_000_000_000:
        raise SystemExit(f"primary output {total_bytes} exceeds the 1 GB cap")
    manifest = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    mseries = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(mseries) != set(realized):
        raise SystemExit(f"manifest primary series {sorted(mseries)} != {sorted(realized)}")
    for sid, (n, b) in realized.items():
        if n < 5 or b // 4 < 10_000:
            raise SystemExit(f"floor violated for {sid}: samples={n} bytes={b}")
        if mseries[sid]["sample_count"] != n or mseries[sid]["total_size_bytes"] != b:
            raise SystemExit(f"manifest {sid} sample_count/total_size_bytes "
                             f"{mseries[sid]['sample_count']}/{mseries[sid]['total_size_bytes']} "
                             f"!= realized {n}/{b}")
        print(f"verified series {sid} samples={n} bytes={b}")
    print(f"verified samples={len(rows)} bytes={total_bytes}")


if __name__ == "__main__":
    main()
