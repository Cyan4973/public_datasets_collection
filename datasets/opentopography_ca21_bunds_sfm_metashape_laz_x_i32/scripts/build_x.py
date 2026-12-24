#!/usr/bin/env python3
"""Build: decode each pinned CA21_Bunds LAZ tile and emit its stored X codes.

For every tile in sources.tsv (local file downloads/<id>/tiles/<tile>):
  * decode all LASzip chunks with the repository decoder tools/laz/laszip.py
    (compressor 2, point-wise chunked, v2 items POINT10 + RGB12 + BYTE(3),
    50,000-point chunks);
  * take bytes 0..3 of every 29-byte PDRF-2 record (the LAS X field, a signed
    32-bit little-endian integer code; easting in metres = X * 0.001 + the
    tile's header X offset, UTM 11N ITRF14) in stored file order, i.e. the
    order Agisoft Metashape exported the dense cloud. No scale or offset is
    applied and nothing is re-sorted;
  * integrity checks against the LAS header: decoded point count equals the
    header and the pinned count; the 5 legacy points-by-return counts
    (return number = low 3 bits of byte 14); every decoded X/Y/Z, after
    scale and offset, inside the header bounds (half a scale step slack);
    the header X offset and X bounds equal the pinned values;
  * write the X codes unchanged as raw little-endian int32, one sample per
    tile; the tile's header X offset and scale go to the index as metadata.
No missing-value handling exists: every point record is emitted.
"""
import argparse
import array
import collections
import hashlib
import json
import multiprocessing
import os
import struct
import sys
import time

DATASET_ID = "opentopography_ca21_bunds_sfm_metashape_laz_x_i32"
SERIES_ID = "ca21_sfm_x_code_i32"
RLEN = 29
SCALE = 0.001
MAX_DOMINANT_SHARE = 0.5
MIN_DISTINCT = 64
MAX_PRIMARY_BYTES = 1_000_000_000
XYZ = struct.Struct("<iii17x")


def read_sources(path):
    rows = []
    for line in open(path, encoding="utf-8").read().splitlines()[1:]:
        f = line.split("\t")
        rows.append({"tile": f[0], "size": int(f[1]), "last_modified": f[2], "url": f[3],
                     "point_count": int(f[4]), "x_offset": float(f[5]),
                     "x_min": float(f[6]), "x_max": float(f[7])})
    return rows


def sample_name(tile):
    # SSAF_..._ellhts-20-39.laz -> ellhts-20-39.bin
    return tile.rsplit("_", 1)[1].replace(".laz", ".bin")


def decode_tile(job):
    path, out_path, row, laz_dir = job
    sys.path.insert(0, laz_dir)  # job-carried: workers may be spawned, not forked
    import laszip  # repository decoder
    t0 = time.time()
    hdr = laszip.read_header(path)
    if (hdr["version"], hdr["point_format"], hdr["point_record_length"]) != ("1.2", 2, RLEN):
        raise RuntimeError(f"{path}: unexpected LAS layout {hdr['version']} "
                           f"pf{hdr['point_format']} rl{hdr['point_record_length']}")
    if hdr["generating_software"] != "Agisoft Metashape":
        raise RuntimeError(f"{path}: generating software {hdr['generating_software']!r}")
    if hdr["point_count"] != row["point_count"]:
        raise RuntimeError(f"{path}: header count {hdr['point_count']} != pinned {row['point_count']}")
    if tuple(hdr["scale"]) != (SCALE, SCALE, SCALE) or hdr["offset"][0] != row["x_offset"]:
        raise RuntimeError(f"{path}: scale {hdr['scale']} / X offset {hdr['offset'][0]} not as pinned")
    if (hdr["min"][0], hdr["max"][0]) != (row["x_min"], row["x_max"]):
        raise RuntimeError(f"{path}: header X bounds {hdr['min'][0]}..{hdr['max'][0]} not as pinned")
    payload = bytearray()
    returns = collections.Counter()
    lo = [2**31] * 3
    hi = [-2**31] * 3
    chunks = 0
    for _idx, n, recs in laszip.iter_chunks(path, header=hdr):
        chunks += 1
        if len(recs) < n * RLEN:
            raise RuntimeError(f"{path}: short chunk")
        recs = bytes(recs[: n * RLEN])
        part = bytearray(4 * n)
        for b in range(4):
            part[b::4] = recs[b::RLEN]
        payload += part
        for b, c in collections.Counter(recs[14::RLEN]).items():
            returns[b & 0x07] += c
        xs, ys, zs = zip(*XYZ.iter_unpack(recs))
        lo = [min(lo[0], min(xs)), min(lo[1], min(ys)), min(lo[2], min(zs))]
        hi = [max(hi[0], max(xs)), max(hi[1], max(ys)), max(hi[2], max(zs))]
    count = len(payload) // 4
    if count != hdr["point_count"]:
        raise RuntimeError(f"{path}: decoded {count} points, header says {hdr['point_count']}")
    by_return = [returns.get(r, 0) for r in range(1, 6)]
    if by_return != list(hdr["legacy_points_by_return"]):
        raise RuntimeError(f"{path}: decoded points-by-return {by_return} != header "
                           f"{hdr['legacy_points_by_return']}")
    for axis in range(3):
        s, o = hdr["scale"][axis], hdr["offset"][axis]
        dmin, dmax = lo[axis] * s + o, hi[axis] * s + o
        if dmin < hdr["min"][axis] - s / 2 or dmax > hdr["max"][axis] + s / 2:
            raise RuntimeError(f"{path}: axis {axis} decoded range {dmin}..{dmax} outside header "
                               f"{hdr['min'][axis]}..{hdr['max'][axis]}")
    vals = array.array("i")
    vals.frombytes(bytes(payload))
    if sys.byteorder != "little":
        vals.byteswap()
    hist = collections.Counter(vals)
    top_value, top_count = hist.most_common(1)[0]
    if len(hist) < MIN_DISTINCT:
        raise RuntimeError(f"{path}: only {len(hist)} distinct X codes")
    if top_count > MAX_DOMINANT_SHARE * count:
        raise RuntimeError(f"{path}: X code {top_value} covers {top_count}/{count} points")
    runs = 1 + sum(1 for i in range(1, count) if vals[i] != vals[i - 1])
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(payload)
    os.replace(tmp, out_path)
    s, o = hdr["scale"][0], hdr["offset"][0]
    return {
        "points": count,
        "chunks": chunks,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "min_value": min(hist),
        "max_value": max(hist),
        "distinct_values": len(hist),
        "dominant_value": top_value,
        "dominant_share": round(top_count / count, 6),
        "mean_run_length": round(count / runs, 3),
        "easting_min_m": round(min(hist) * s + o, 3),
        "easting_max_m": round(max(hist) * s + o, 3),
        "x_offset": o,
        "x_scale": s,
        "points_by_return": by_return,
        "seconds": round(time.time() - t0, 1),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--laz-dir", required=True)
    ap.add_argument("--jobs", type=int, default=0)
    a = ap.parse_args()
    laz_dir = os.path.abspath(a.laz_dir)
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID, "tiles")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    rows = read_sources(a.sources)
    expected = {sample_name(r["tile"]) for r in rows}
    if len(expected) != len(rows):
        raise SystemExit("duplicate tiles in sources.tsv")
    for name in os.listdir(sdir):
        if name not in expected:
            os.remove(os.path.join(sdir, name))  # stale output from an earlier build
    jobs = []
    for r in rows:
        src = os.path.join(dl, r["tile"])
        if not os.path.isfile(src) or os.path.getsize(src) != r["size"]:
            raise SystemExit(f"missing or incomplete download (run download.sh): {src}")
        jobs.append((src, os.path.join(sdir, sample_name(r["tile"])), r, laz_dir))
    n_jobs = a.jobs or min(16, os.cpu_count() or 1)
    t0 = time.time()
    order = sorted(range(len(jobs)), key=lambda i: -rows[i]["point_count"])  # largest first
    with multiprocessing.Pool(n_jobs) as pool:
        unordered = pool.map(decode_tile, [jobs[i] for i in order], chunksize=1)
    results = [None] * len(jobs)
    for i, res in zip(order, unordered):
        results[i] = res
    index_rows = []
    per_tile = []
    total_values = 0
    for r, res in zip(rows, results):
        name = sample_name(r["tile"])
        total_values += res["points"]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": res["points"] * 4,
            "value_count": res["points"],
            "min_value": res["min_value"],
            "max_value": res["max_value"],
            "sha256": res["sha256"],
            "x_scale": res["x_scale"],
            "x_offset": res["x_offset"],
            "source_tile": r["tile"],
            "source_url": r["url"],
        })
        per_tile.append({"tile": r["tile"], **res})
        print(f"tile {name} points={res['points']} chunks={res['chunks']} "
              f"distinct={res['distinct_values']} codes={res['min_value']}..{res['max_value']} "
              f"easting_m={res['easting_min_m']}..{res['easting_max_m']} "
              f"dominant_share={res['dominant_share']} mean_run={res['mean_run_length']} "
              f"t={res['seconds']}s", flush=True)
    total_bytes = total_values * 4
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary output {total_bytes} exceeds cap")
    sizes = sorted(row["value_count"] for row in index_rows)
    median = (sizes[(len(sizes) - 1) // 2] + sizes[len(sizes) // 2]) / 2
    if total_values < 10_000 or median < 1000:
        raise SystemExit(f"floor violated: values={total_values} median={median}")
    index_path = os.path.join(idir, "samples.jsonl")
    with open(index_path + ".tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path + ".tmp", index_path)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_sample_values": median,
        "max_dominant_share": max(t["dominant_share"] for t in per_tile),
        "tiles": per_tile,
    }
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(f"samples={len(index_rows)} values={total_values} bytes={total_bytes} median={median} "
          f"max_dominant_share={stats['max_dominant_share']} elapsed={time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
