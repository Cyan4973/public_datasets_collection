#!/usr/bin/env python3
"""Build: decode each pinned COPC tile and emit its per-point stored Z codes.

For every tile in sources.tsv (local file under downloads/<id>/tiles/):
  * decode all LASzip chunks with the repository decoder tools/laz/laszip.py
    (compressor 3, POINT14 v3 item, variable COPC chunks; every layer decoder
    must consume exactly its layer bytes or LazError is raised);
  * take bytes 8..11 of every 30-byte PDRF-6 record (the LAS Z field, a
    signed 32-bit little-endian integer code; height = Z * 0.01 m + header Z
    offset) in stored file order, i.e. the COPC octree-node (chunk) order
    written by NOAA OCM, point order within a node as stored. No scale or
    offset is applied and nothing is re-sorted;
  * integrity checks against the LAS header: decoded point count equals the
    header and the pinned count, the 15 extended points-by-return counts
    (return number = low nibble of byte 14), and decoded X/Y/Z inside the
    header bounds (half a scale step slack);
  * write the Z codes unchanged as raw little-endian int32, one sample per
    tile; the tile's header Z offset and scale go to the index as metadata.
No missing-value handling exists: every point record is emitted, including
noise (class 7) and no-bottom-found (class 45) returns.
"""
import argparse
import collections
import hashlib
import json
import multiprocessing
import os
import struct
import sys
import time
import array

DATASET_ID = "noaa_ngs_usvi2019_topobathy_vq880gii_laz_z_i32"
SERIES_ID = "usvi_topobathy_z_code_i32"
RLEN = 30
Z_OFFSET = 8
CLASS_OFFSET = 16
MAX_DOMINANT_SHARE = 0.5
MIN_DISTINCT = 64
MAX_PRIMARY_BYTES = 1_000_000_000
XYZ = struct.Struct("<iii18x")

LAZ_DIR = None


def read_sources(path):
    rows = []
    for line in open(path, encoding="utf-8").read().splitlines()[1:]:
        f = line.split("\t")
        rows.append({"block": f[0], "tile": f[1], "size": int(f[2]), "etag": f[3],
                     "url": f[5], "point_count": int(f[6]), "z_offset": float(f[7])})
    return rows


def sample_name(tile):
    return tile.replace("/", "__").replace(".copc.laz", ".bin")


def decode_tile(job):
    path, out_path, pinned_count, pinned_z_offset, laz_dir = job
    sys.path.insert(0, laz_dir)  # job-carried: workers may be spawned, not forked
    import laszip  # repository decoder
    t0 = time.time()
    hdr = laszip.read_header(path)
    if hdr["version"] != "1.4" or hdr["point_format"] != 6 or hdr["point_record_length"] != RLEN:
        raise RuntimeError(f"{path}: unexpected LAS layout {hdr['version']} "
                           f"pf{hdr['point_format']} rl{hdr['point_record_length']}")
    if hdr["point_count"] != pinned_count:
        raise RuntimeError(f"{path}: header count {hdr['point_count']} != pinned {pinned_count}")
    if tuple(hdr["scale"]) != (0.01, 0.01, 0.01) or hdr["offset"][2] != pinned_z_offset:
        raise RuntimeError(f"{path}: scale {hdr['scale']} / Z offset {hdr['offset'][2]} not as pinned")
    payload = bytearray()
    returns = collections.Counter()
    classes = collections.Counter()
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
            part[b::4] = recs[Z_OFFSET + b::RLEN]
        payload += part
        for b, c in collections.Counter(recs[14::RLEN]).items():
            returns[b & 0x0F] += c
        classes.update(recs[CLASS_OFFSET::RLEN])
        xs, ys, zs = zip(*XYZ.iter_unpack(recs))
        lo = [min(lo[0], min(xs)), min(lo[1], min(ys)), min(lo[2], min(zs))]
        hi = [max(hi[0], max(xs)), max(hi[1], max(ys)), max(hi[2], max(zs))]
    count = len(payload) // 4
    if count != hdr["point_count"]:
        raise RuntimeError(f"{path}: decoded {count} points, header says {hdr['point_count']}")
    by_return = [returns.get(r, 0) for r in range(1, 16)]
    if by_return != list(hdr["points_by_return_64"]):
        raise RuntimeError(f"{path}: decoded points-by-return {by_return} != header "
                           f"{hdr['points_by_return_64']}")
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
        raise RuntimeError(f"{path}: only {len(hist)} distinct Z codes")
    if top_count > MAX_DOMINANT_SHARE * count:
        raise RuntimeError(f"{path}: Z code {top_value} covers {top_count}/{count} points")
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(payload)
    os.replace(tmp, out_path)
    s, o = hdr["scale"][2], hdr["offset"][2]
    return {
        "points": count,
        "chunks": chunks,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "min_value": min(hist),
        "max_value": max(hist),
        "distinct_values": len(hist),
        "dominant_value": top_value,
        "dominant_share": round(top_count / count, 6),
        "height_min_m": round(min(hist) * s + o, 4),
        "height_max_m": round(max(hist) * s + o, 4),
        "z_offset": o,
        "z_scale": s,
        "classes": {str(k): classes[k] for k in sorted(classes)},
        "points_by_return": by_return,
        "seconds": round(time.time() - t0, 1),
    }


def main():
    global LAZ_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--laz-dir", required=True)
    ap.add_argument("--jobs", type=int, default=0)
    a = ap.parse_args()
    LAZ_DIR = os.path.abspath(a.laz_dir)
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
        src = os.path.join(dl, r["tile"].replace("/", "__"))
        if not os.path.isfile(src) or os.path.getsize(src) != r["size"]:
            raise SystemExit(f"missing or incomplete download (run download.sh): {src}")
        jobs.append((src, os.path.join(sdir, sample_name(r["tile"])), r["point_count"], r["z_offset"], LAZ_DIR))
    n_jobs = a.jobs or min(16, os.cpu_count() or 1)
    t0 = time.time()
    # Largest tiles first so the pool finishes evenly.
    order = sorted(range(len(jobs)), key=lambda i: -rows[i]["point_count"])
    with multiprocessing.Pool(n_jobs) as pool:
        unordered = pool.map(decode_tile, [jobs[i] for i in order], chunksize=1)
    results = [None] * len(jobs)
    for i, res in zip(order, unordered):
        results[i] = res
    index_rows = []
    total_values = 0
    per_tile = []
    class_totals = collections.Counter()
    for r, res in zip(rows, results):
        name = sample_name(r["tile"])
        total_values += res["points"]
        class_totals.update({int(k): v for k, v in res["classes"].items()})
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
            "z_scale": res["z_scale"],
            "z_offset": res["z_offset"],
            "source_tile": r["tile"],
            "source_url": r["url"],
        })
        per_tile.append({"tile": r["tile"], **res})
        print(f"tile {r['tile']} points={res['points']} chunks={res['chunks']} "
              f"distinct={res['distinct_values']} codes={res['min_value']}..{res['max_value']} "
              f"height_m={res['height_min_m']}..{res['height_max_m']} z_offset={res['z_offset']} "
              f"dominant_share={res['dominant_share']} classes={res['classes']} t={res['seconds']}s",
              flush=True)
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
        "class_totals": {str(k): class_totals[k] for k in sorted(class_totals)},
        "max_dominant_share": max(t["dominant_share"] for t in per_tile),
        "tiles": per_tile,
    }
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(f"samples={len(index_rows)} values={total_values} bytes={total_bytes} median={median} "
          f"classes={stats['class_totals']} max_dominant_share={stats['max_dominant_share']} "
          f"elapsed={time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
