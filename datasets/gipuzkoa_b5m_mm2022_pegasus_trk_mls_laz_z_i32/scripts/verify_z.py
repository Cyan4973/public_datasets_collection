#!/usr/bin/env python3
"""Verify: independently re-derive every Z-code sample and check the index.

Independent of build_z.py: re-reads sources.tsv and the downloaded tiles,
re-decodes every tile with tools/laz/laszip.py, and extracts the Z field with
struct.iter_unpack('<8xi22x') per 34-byte record (build uses byte slicing).
Every stored sample must equal the re-derived values exactly. Also checks:
the index has exactly one row per pinned tile with the required fields and
consistent sizes/counts/min/max/sha256/Z scale/offset; every decoded Z code
times 0.001 lies within the pinned header Z bounds; no stray sample files;
each sample is non-constant, has >= 64 distinct values and no value above
50 % (same policy as build: every point emitted, no missing values);
manifest sample_count and total_size_bytes equal the realized output; floors
and the 1 GB cap hold.
"""
import argparse
import hashlib
import json
import multiprocessing
import os
import struct
import sys
import tomllib

DATASET_ID = "gipuzkoa_b5m_mm2022_pegasus_trk_mls_laz_z_i32"
SERIES_ID = "b5m_mm2022_mls_z_code_i32"
RLEN = 34
REC = struct.Struct("<8xi22x")
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def check_tile(job):
    src, sample_path, pinned, min_z, max_z, laz_dir = job
    sys.path.insert(0, laz_dir)  # job-carried: workers may be spawned, not forked
    import laszip  # repository decoder
    hdr = laszip.read_header(src)
    if (hdr["version"], hdr["point_format"], hdr["point_record_length"]) != ("1.2", 3, RLEN):
        raise RuntimeError(f"{src}: unexpected layout")
    if hdr["point_count"] != pinned:
        raise RuntimeError(f"{src}: point count {hdr['point_count']} != pinned {pinned}")
    if hdr["scale"][2] != 0.001 or hdr["offset"][2] != 0.0:
        raise RuntimeError(f"{src}: Z scale/offset unexpected")
    lo_code = round(min_z * 1000) - 1
    hi_code = round(max_z * 1000) + 1
    sha = hashlib.sha256()
    hist = {}
    n_total = 0
    with open(sample_path, "rb") as fh:
        for _i, n, recs in laszip.iter_chunks(src, header=hdr):
            vals = [v for (v,) in REC.iter_unpack(bytes(recs[: n * RLEN]))]
            expect = struct.pack(f"<{n}i", *vals)
            got = fh.read(4 * n)
            if got != expect:
                raise RuntimeError(f"{sample_path}: mismatch in points {n_total}..{n_total + n}")
            sha.update(got)
            for v in vals:
                hist[v] = hist.get(v, 0) + 1
            n_total += n
        if fh.read(1):
            raise RuntimeError(f"{sample_path}: trailing bytes beyond {n_total} values")
    if n_total != pinned:
        raise RuntimeError(f"{src}: decoded {n_total} points != {pinned}")
    if min(hist) < lo_code or max(hist) > hi_code:
        raise RuntimeError(f"{src}: Z codes {min(hist)}..{max(hist)} outside header {min_z}..{max_z} m")
    top = max(hist.values())
    if len(hist) < 64 or top > 0.5 * n_total:
        raise RuntimeError(f"{sample_path}: degenerate (distinct={len(hist)} top={top}/{n_total})")
    return {"values": n_total, "sha256": sha.hexdigest(), "min": min(hist), "max": max(hist),
            "distinct": len(hist), "top_share": top / n_total}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--laz-dir", required=True)
    ap.add_argument("--jobs", type=int, default=0)
    a = ap.parse_args()
    laz_dir = os.path.abspath(a.laz_dir)
    root = a.data_root
    tiles = []
    for line in open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8").read().splitlines()[1:]:
        f = line.split("\t")
        tiles.append({"zip": f[0], "member": f[1], "crc32": f[2], "size": int(f[4]),
                      "points": int(f[8]), "min_z": float(f[9]), "max_z": float(f[10]), "url": f[11]})
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(index_path, encoding="utf-8") if l.strip()]
    if len(rows) != len(tiles):
        raise SystemExit(f"index has {len(rows)} rows, sources.tsv has {len(tiles)} tiles")
    by_member = {}
    for row in rows:
        for k in INDEX_KEYS:
            if k not in row:
                raise SystemExit(f"index row lacks {k}: {row}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            raise SystemExit(f"index row has wrong type fields: {row}")
        if row["sample_size_bytes"] != 4 * row["value_count"]:
            raise SystemExit(f"size/count mismatch: {row}")
        if row["source_member"] in by_member:
            raise SystemExit(f"duplicate index row for {row['source_member']}")
        by_member[row["source_member"]] = row
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    expected_files = set()
    jobs = []
    for t in tiles:
        row = by_member.get(t["member"])
        if row is None:
            raise SystemExit(f"no index row for {t['member']}")
        name = t["member"].replace(".laz", ".bin")
        if (row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name}" or row["source_url"] != t["url"]
                or row["source_zip"] != t["zip"] or row["source_member_crc32"] != t["crc32"]):
            raise SystemExit(f"index path/url/zip/crc mismatch for {t['member']}")
        if row["value_count"] != t["points"]:
            raise SystemExit(f"{t['member']}: index count {row['value_count']} != pinned {t['points']}")
        if row["z_offset"] != 0.0 or row["z_scale"] != 0.001:
            raise SystemExit(f"{t['member']}: index Z offset/scale unexpected")
        sample = os.path.join(root, row["sample_path"])
        if os.path.getsize(sample) != row["sample_size_bytes"]:
            raise SystemExit(f"{sample}: file size != index")
        src = os.path.join(root, "downloads", DATASET_ID, "tiles", t["member"])
        if os.path.getsize(src) != t["size"]:
            raise SystemExit(f"{src}: size != pinned")
        expected_files.add(name)
        jobs.append((src, sample, t["points"], t["min_z"], t["max_z"], laz_dir))
    stray = set(os.listdir(sdir)) - expected_files
    if stray:
        raise SystemExit(f"stray sample files: {sorted(stray)[:5]}")
    n_jobs = a.jobs or min(32, os.cpu_count() or 1)
    with multiprocessing.Pool(n_jobs) as pool:
        results = pool.map(check_tile, jobs, chunksize=1)
    total_values = 0
    for t, res in zip(tiles, results):
        row = by_member[t["member"]]
        if (res["sha256"], res["min"], res["max"]) != (row["sha256"], row["min_value"], row["max_value"]):
            raise SystemExit(f"{t['member']}: sha256/min/max differ from index")
        total_values += res["values"]
        print(f"ok {t['member']} values={res['values']} codes={res['min']}..{res['max']} "
              f"distinct={res['distinct']} top_share={res['top_share']:.4f}", flush=True)
    total_bytes = 4 * total_values
    counts = sorted(r["value_count"] for r in rows)
    median = (counts[(len(counts) - 1) // 2] + counts[len(counts) // 2]) / 2
    if total_values < 10_000 or median < 1000 or total_bytes > 1_000_000_000:
        raise SystemExit(f"floor/cap violated: values={total_values} median={median} bytes={total_bytes}")
    manifest = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest lacks the primary series")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/"
                         f"{series[0]['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    print(f"verified samples={len(rows)} values={total_values} bytes={total_bytes} median={median}")


if __name__ == "__main__":
    main()
