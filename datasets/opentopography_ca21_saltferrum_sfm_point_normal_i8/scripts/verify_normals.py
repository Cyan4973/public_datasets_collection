#!/usr/bin/env python3
"""Verify: independently re-derive every normal z / x sample and check the index.

Independent of build_normals.py / lazprefix.py: for each pinned tile it
rebuilds a SPARSE copy of the original LAZ file in a temporary directory
(prefix bytes at offset 0, chunk-table tail at table_offset, apparent size =
the pinned source file size; the gap is a hole), then lets the repository
decoder handle it as a normal file: laszip.read_header() (real file size),
laszip.read_chunk_table() (the decoder's own chunk-table reader, which follows
the stored table pointer) and laszip.iter_chunks(max_points=prefix_points).
The extra-bytes descriptor is parsed here again from the raw VLR payload
(struct, not lazprefix). The normal triple is extracted with
struct.iter_unpack('<26x3b') per record (build uses byte-lane slicing).
Checks:
  * layout: LAS 1.2, PDRF 2, 29-byte records, 3 extra bytes, exactly one
    LASF_Spec/4 descriptor (192 bytes) with data_type 22, name 'normals',
    scale 1/127 on all three elements;
  * decoded point count == pinned prefix_points;
  * every stored sample equals the re-derived int8 values byte for byte
    (z = element 2, x = element 0 of the triple);
  * field identity: per point norm of the triple; median in [125.5, 127.0]
    and >= 99 % within [124, 127.5];
  * each sample >= 16 distinct values, no value above 95 %;
  * index rows: required fields, type fields, size == count == prefix_points,
    sha256 and min/max computed on the stored int8, source URL/tile;
  * no stray sample files; manifest sample_count / total_size_bytes per series
    equal the realized output; floors and the 1 GB cap.
"""
import argparse
import hashlib
import json
import multiprocessing
import os
import statistics
import struct
import sys
import tempfile
import tomllib

DATASET_ID = "opentopography_ca21_saltferrum_sfm_point_normal_i8"
SERIES = {"ca21_sfm_normal_z_i8": 2, "ca21_sfm_normal_x_i8": 0}
RLEN = 29
TRIPLE = struct.Struct("<26x3b")
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def check_tile(job):
    row, pre, tl, sample_paths, laz_dir, tmp_root = job
    sys.path.insert(0, laz_dir)
    import laszip  # repository decoder
    size = int(row["size_bytes"])
    table_offset = int(row["table_offset"])
    npts = int(row["prefix_points"])
    with tempfile.TemporaryDirectory(dir=tmp_root) as td:
        sparse = os.path.join(td, row["tile"])
        with open(sparse, "wb") as out:
            out.write(open(pre, "rb").read())
            out.seek(table_offset)
            out.write(open(tl, "rb").read())
            out.truncate(size)
        if os.path.getsize(sparse) != size:
            raise RuntimeError(f"{sparse}: sparse reconstruction has the wrong size")
        hdr = laszip.read_header(sparse)
        if (hdr["version"], hdr["point_format"], hdr["point_record_length"]) != ("1.2", 2, RLEN):
            raise RuntimeError(f"{pre}: unexpected layout")
        if hdr["point_count"] != int(row["point_count"]):
            raise RuntimeError(f"{pre}: point count not as pinned")
        eb = [v for v in hdr["vlrs"] if v["user_id"] == "LASF_Spec" and v["record_id"] == 4]
        if len(eb) != 1 or len(eb[0]["data"]) != 192:
            raise RuntimeError(f"{pre}: not exactly one extra-bytes descriptor")
        d = eb[0]["data"]
        name = d[4:36].rstrip(b"\0")
        scale = struct.unpack_from("<3d", d, 112)
        if d[2] != 22 or name != b"normals" or any(abs(s - 1 / 127) > 1e-12 for s in scale):
            raise RuntimeError(f"{pre}: descriptor type {d[2]} name {name!r} scale {scale}")
        with open(sparse, "rb") as fh:
            table = laszip.read_chunk_table(fh, hdr)
        if table["table_offset"] != table_offset or not table["entries"]:
            raise RuntimeError(f"{pre}: chunk table not found at {table_offset} ({table['note']})")
        take = int(row["prefix_chunks"])
        first = [nb for _c, nb in table["entries"][:take]]
        if ",".join(map(str, first)) != row["chunk_bytes"] or \
                hdr["offset_to_point_data"] + 8 + sum(first) != int(row["prefix_bytes"]):
            raise RuntimeError(f"{pre}: chunk sizes / prefix end differ from pinned")
        triples = []
        for _i, n, recs in laszip.iter_chunks(sparse, max_points=npts, header=hdr):
            triples.extend(TRIPLE.iter_unpack(bytes(recs[: n * RLEN])))
    if len(triples) != npts:
        raise RuntimeError(f"{pre}: decoded {len(triples)} points, pinned {npts}")
    norms = [(a * a + b * b + c * c) ** 0.5 for a, b, c in triples]
    med = statistics.median(norms)
    band = sum(1 for v in norms if 124 <= v <= 127.5)
    if not (125.5 <= med <= 127.0) or band < 0.99 * npts:
        raise RuntimeError(f"{pre}: normals not unit vectors (median {med:.2f}, band {band}/{npts})")
    out = {"tile": row["tile"], "values": npts, "median_norm": med, "series": {}}
    for sid, el in SERIES.items():
        vals = [t[el] for t in triples]
        expect = struct.pack(f"<{npts}b", *vals)
        got = open(sample_paths[sid], "rb").read()
        if got != expect:
            raise RuntimeError(f"{sample_paths[sid]}: differs from the re-derived values")
        hist = {}
        for v in vals:
            hist[v] = hist.get(v, 0) + 1
        top = max(hist.values())
        if len(hist) < 16 or top > 0.95 * npts:
            raise RuntimeError(f"{sample_paths[sid]}: degenerate (distinct={len(hist)} top={top})")
        out["series"][sid] = {"sha256": hashlib.sha256(got).hexdigest(), "min": min(vals),
                              "max": max(vals), "distinct": len(hist), "top_share": top / npts}
    return out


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
    tiles = [dict(zip(cols, l.split("\t"))) for l in lines[1:]]
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(index_path, encoding="utf-8") if l.strip()]
    by_key = {}
    for row in rows:
        for k in INDEX_KEYS:
            if k not in row:
                raise SystemExit(f"index row lacks {k}: {row}")
        if row["series_id"] not in SERIES or (row["dataset_id"], row["numeric_kind"], row["bit_width"],
                                              row["endianness"], row["element_size_bytes"]) != \
                (DATASET_ID, "int", 8, "little", 1):
            raise SystemExit(f"index row has wrong type fields: {row}")
        if row["sample_size_bytes"] != row["value_count"]:
            raise SystemExit(f"size/count mismatch: {row}")
        key = (row["series_id"], row["source_tile"])
        if key in by_key:
            raise SystemExit(f"duplicate index row for {key}")
        by_key[key] = row
    sdirs = {sid: os.path.join(root, "samples", DATASET_ID, sid) for sid in SERIES}
    dl = os.path.join(root, "downloads", DATASET_ID)
    tmp_root = tempfile.gettempdir()
    jobs = []
    for t in tiles:
        name = t["tile"][: -len(".laz")] + ".bin"
        pre = os.path.join(dl, "prefixes", t["tile"])
        tl = os.path.join(dl, "tails", t["tile"])
        if os.path.getsize(pre) != int(t["prefix_bytes"]) or os.path.getsize(tl) != int(t["tail_bytes"]):
            raise SystemExit(f"{t['tile']}: downloaded prefix/tail size differs from pinned")
        jobs.append((t, pre, tl, {sid: os.path.join(sdirs[sid], name) for sid in SERIES}, laz_dir, tmp_root))
    order = sorted(range(len(jobs)), key=lambda i: -int(tiles[i]["prefix_points"]))
    n_jobs = a.jobs or min(32, os.cpu_count() or 1)
    with multiprocessing.Pool(n_jobs) as pool:
        done = pool.map(check_tile, [jobs[i] for i in order], chunksize=1)
    results = [None] * len(jobs)
    for i, res in zip(order, done):
        results[i] = res
    totals = {sid: [0, 0] for sid in SERIES}
    for t, res in zip(tiles, results):
        name = t["tile"][: -len(".laz")] + ".bin"
        for sid in SERIES:
            row = by_key.get((sid, t["tile"]))
            if row is None:
                raise SystemExit(f"{t['tile']}: no index row for {sid}")
            if row["sample_path"] != f"samples/{DATASET_ID}/{sid}/{name}" or row["source_url"] != t["url"]:
                raise SystemExit(f"{t['tile']}: index path/url mismatch")
            if row["value_count"] != res["values"]:
                raise SystemExit(f"{t['tile']}: index value_count differs")
            s = res["series"][sid]
            if (s["sha256"], s["min"], s["max"]) != (row["sha256"], row["min_value"], row["max_value"]):
                raise SystemExit(f"{t['tile']}: {sid} sha256/min/max differ from index")
            totals[sid][0] += 1
            totals[sid][1] += res["values"]
        print(f"ok {t['tile']} values={res['values']} median_norm={res['median_norm']:.2f} "
              + " ".join(f"{sid}=[{s['min']},{s['max']}] distinct={s['distinct']} top={s['top_share']:.4f}"
                         for sid, s in res["series"].items()), flush=True)
    if len(rows) != len(SERIES) * len(tiles):
        raise SystemExit(f"index has {len(rows)} rows, expected {len(SERIES) * len(tiles)}")
    for sid, d in sdirs.items():
        expected = {t["tile"][: -len(".laz")] + ".bin" for t in tiles}
        stray = set(os.listdir(d)) - expected
        if stray:
            raise SystemExit(f"stray sample files in {sid}: {sorted(stray)[:5]}")
    total_bytes = sum(v for _, v in totals.values())
    if total_bytes > 1_000_000_000 or any(n < 5 or v < 10_000 for n, v in totals.values()):
        raise SystemExit(f"floor/cap violated: {totals}")
    manifest = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    for sid, (n, v) in totals.items():
        series = [s for s in manifest["series"] if s["id"] == sid]
        if len(series) != 1:
            raise SystemExit(f"manifest lacks series {sid}")
        if series[0]["sample_count"] != n or series[0]["total_size_bytes"] != v:
            raise SystemExit(f"manifest {sid} sample_count/total_size_bytes {series[0]['sample_count']}/"
                             f"{series[0]['total_size_bytes']} != realized {n}/{v}")
    print(f"verified tiles={len(tiles)} totals={totals} bytes={total_bytes}")


if __name__ == "__main__":
    main()
