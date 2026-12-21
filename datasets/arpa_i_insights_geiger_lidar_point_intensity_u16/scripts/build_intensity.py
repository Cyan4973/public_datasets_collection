#!/usr/bin/env python3
"""Build: decode each pinned INSIGHTS COPC tile and emit its per-point intensity array.

For every tile in sources.tsv (local file under downloads/<id>/tiles/):
  * decode all LASzip chunks with the repository decoder tools/laz/laszip.py.
    The tiles use compressor 3 with POINT14 v3 + RGB14 v3 items and variable
    COPC chunks, and every layer decoder must consume exactly its layer bytes
    or LazError is raised;
  * take bytes 12..13 of every 36-byte PDRF-7 record (the LAS Intensity
    field, unsigned 16-bit little-endian) in stored file order. That is the
    COPC octree-node (chunk) order written by the producer (PDAL), with
    points inside a node in their stored order;
  * check integrity against the LAS header:
      - the decoded point count equals the header and the pinned count;
      - the 15 extended points-by-return counts match (return number is the
        low nibble of byte 14);
      - decoded X/Y/Z fall inside the header bounds, with half a scale step
        of slack;
  * check the empirical Geiger-mode intensity lattice (scripts/lattice.py);
    an off-lattice value fails the build;
  * write the intensity values unchanged as raw little-endian uint16, one
    sample per tile.
There is no missing-value handling: every point record is emitted. Bytes
14..35 (return byte, flags, classification, user data, scan angle, point
source id, GPS time, RGB) are recorded as distinct-value counts in the stats
and are not emitted. They were constant in every probed tile.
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

DATASET_ID = "arpa_i_insights_geiger_lidar_point_intensity_u16"
SERIES_ID = "insights_geiger_intensity_u16"
RLEN = 36
INTENSITY_OFFSET = 12
MAX_DOMINANT_SHARE = 0.5
MIN_DISTINCT = 40
MAX_PRIMARY_BYTES = 1_000_000_000
XYZ = struct.Struct("<iii24x")
HERE = os.path.dirname(os.path.abspath(__file__))


def read_sources(path):
    rows = []
    for line in open(path, encoding="utf-8").read().splitlines()[1:]:
        f = line.split("\t")
        rows.append({"sortie": f[0], "tile": f[1], "size": int(f[2]), "etag": f[3],
                     "url": f[5], "point_count": int(f[6])})
    return rows


def local_name(tile):
    return tile.replace("/", "__")


def sample_name(tile):
    return local_name(tile).replace(".copc.laz", ".bin")


def decode_tile(job):
    path, out_path, pinned_count, laz_dir = job
    sys.path.insert(0, laz_dir)
    sys.path.insert(0, HERE)
    import laszip  # repository decoder
    from lattice import check_lattice

    t0 = time.time()
    hdr = laszip.read_header(path)
    if hdr["version"] != "1.4" or hdr["point_format"] != 7 or hdr["point_record_length"] != RLEN:
        raise RuntimeError(f"{path}: unexpected LAS layout {hdr['version']} "
                           f"pf{hdr['point_format']} rl{hdr['point_record_length']}")
    if hdr["point_count"] != pinned_count:
        raise RuntimeError(f"{path}: header count {hdr['point_count']} != pinned {pinned_count}")
    payload = bytearray()
    returns = collections.Counter()
    aux = {off: set() for off in range(14, 36)}
    lo = [2**31] * 3
    hi = [-2**31] * 3
    chunks = 0
    for _idx, n, recs in laszip.iter_chunks(path, header=hdr):
        chunks += 1
        if len(recs) < n * RLEN:
            raise RuntimeError(f"{path}: short chunk")
        recs = bytes(recs[: n * RLEN])
        part = bytearray(2 * n)
        part[0::2] = recs[INTENSITY_OFFSET::RLEN]
        part[1::2] = recs[INTENSITY_OFFSET + 1::RLEN]
        payload += part
        for b, c in collections.Counter(recs[14::RLEN]).items():
            returns[b & 0x0F] += c
        for off in aux:
            if len(aux[off]) < 8:
                aux[off].update(set(recs[off::RLEN]))
        xs, ys, zs = zip(*XYZ.iter_unpack(recs))
        lo = [min(lo[0], min(xs)), min(lo[1], min(ys)), min(lo[2], min(zs))]
        hi = [max(hi[0], max(xs)), max(hi[1], max(ys)), max(hi[2], max(zs))]
    count = len(payload) // 2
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
    hist = collections.Counter(v for (v,) in struct.iter_unpack("<H", payload))
    top_value, top_count = hist.most_common(1)[0]
    if len(hist) < MIN_DISTINCT:
        raise RuntimeError(f"{path}: only {len(hist)} distinct intensity values")
    if top_count > MAX_DOMINANT_SHARE * count:
        raise RuntimeError(f"{path}: value {top_value} covers {top_count}/{count} points")
    ok, msg, sites, pairs, top_level = check_lattice(hist)
    if not ok:
        raise RuntimeError(f"{path}: intensity lattice violated: {msg}")
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(payload)
    os.replace(tmp, out_path)
    return {
        "points": count,
        "chunks": chunks,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "min_value": min(hist),
        "max_value": max(hist),
        "distinct_values": len(hist),
        "lattice_sites": sites,
        "lattice_pair_sites": pairs,
        "lattice_top_level": top_level,
        "dominant_value": top_value,
        "dominant_share": round(top_count / count, 6),
        "mean": round(sum(v * c for v, c in hist.items()) / count, 3),
        "aux_byte_distinct_counts": {str(k): len(v) for k, v in aux.items()},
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
        src = os.path.join(dl, local_name(r["tile"]))
        if not os.path.isfile(src) or os.path.getsize(src) != r["size"]:
            raise SystemExit(f"missing or incomplete download (run download.sh): {src}")
        jobs.append((src, os.path.join(sdir, sample_name(r["tile"])), r["point_count"], laz_dir))
    n_jobs = a.jobs or min(16, os.cpu_count() or 1)
    t0 = time.time()
    with multiprocessing.Pool(n_jobs) as pool:
        results = pool.map(decode_tile, jobs, chunksize=1)
    index_rows = []
    total_values = 0
    per_tile = []
    global_hist_max = 0
    for r, res in zip(rows, results):
        name = sample_name(r["tile"])
        size = res["points"] * 2
        total_values += res["points"]
        global_hist_max = max(global_hist_max, res["max_value"])
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": size,
            "value_count": res["points"],
            "min_value": res["min_value"],
            "max_value": res["max_value"],
            "sha256": res["sha256"],
            "sortie": r["sortie"],
            "source_tile": r["tile"],
            "source_url": r["url"],
        })
        per_tile.append({"tile": r["tile"], **res})
        varying = {k: v for k, v in res["aux_byte_distinct_counts"].items() if v > 1}
        print(f"tile {r['tile']} points={res['points']} chunks={res['chunks']} "
              f"distinct={res['distinct_values']} sites={res['lattice_sites']} "
              f"pairs={res['lattice_pair_sites']} top_level={res['lattice_top_level']} "
              f"range={res['min_value']}..{res['max_value']} "
              f"dominant={res['dominant_value']}@{res['dominant_share']} "
              f"varying_aux_bytes={varying or 'none'} t={res['seconds']}s", flush=True)
    total_bytes = total_values * 2
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary output {total_bytes} exceeds cap")
    sizes = sorted(row["value_count"] for row in index_rows)
    median = (sizes[(len(sizes) - 1) // 2] + sizes[len(sizes) // 2]) / 2
    if median < 1000:
        raise SystemExit(f"median sample size {median} below floor")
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
        "max_value": global_hist_max,
        "tiles": per_tile,
    }
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(f"samples={len(index_rows)} values={total_values} bytes={total_bytes} median={median} "
          f"max={global_hist_max} elapsed={time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
