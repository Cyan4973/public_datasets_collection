#!/usr/bin/env python3
"""Build: decode each pinned tile prefix and emit its stored int8 normal z and x.

For every tile in sources.tsv (local files downloads/<id>/prefixes/<tile> and
downloads/<id>/tails/<tile>):
  * parse the LAS header / VLRs from the prefix and require the common layout
    (lazprefix.check_layout: LAS 1.2, Agisoft Metashape, compressed PDRF 2,
    29-byte records, scale 0.001, compressor 2, 50,000-point chunks,
    POINT10/RGB12/BYTE(3) v2, exactly one extra-bytes descriptor: data_type 22
    = char[3], name 'normals') and the pinned point count / descriptor scale;
  * decode the chunk table from the tail; its first prefix_chunks sizes must
    equal the pinned chunk_bytes and the prefix must end exactly after them;
  * decode the chunks back to back with tools/laz/laszip.py
    decode_pointwise_chunk (50,000 points each; the tile's last chunk may be
    short when the whole tile is taken); the arithmetic decoder must consume
    exactly each chunk's table length;
  * field identity: per point, |(b26, b27, b28)| must be a quantized unit
    vector (descriptor scale 1/127): median norm in [125.5, 127.0] and >= 99 %
    of points with norm in [124, 127.5]; decoded X/Y/Z after scale+offset
    inside the header bounds (half a scale step slack);
  * copy record byte 28 (normal z, signed int8) and record byte 26 (normal x,
    signed int8) unchanged, in stored point order, into two raw int8 arrays.
    Byte 27 (normal y) is not emitted (statistical sibling of x);
  * degeneracy floor per sample and series: >= 16 distinct codes, no code
    above 95 %.
No missing values exist ('normals' is a fixed 3-byte field of every record);
any decode/integrity failure fails the build. No tile is skipped.
"""
import argparse
import collections
import hashlib
import json
import math
import multiprocessing
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lazprefix  # noqa: E402

DATASET_ID = "opentopography_ca21_saltferrum_sfm_point_normal_i8"
SERIES = (("ca21_sfm_normal_z_i8", 28), ("ca21_sfm_normal_x_i8", 26))
RLEN = lazprefix.RLEN
MAX_DOMINANT_SHARE = 0.95
MIN_DISTINCT = 16
MAX_PRIMARY_BYTES = 1_000_000_000
XYZ = struct.Struct("<iii17x")


def read_sources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, l.split("\t"))) for l in lines[1:]]


def sample_name(tile):
    return tile[: -len(".laz")] + ".bin"


def to_signed(b):
    return [v - 256 if v > 127 else v for v in b]


def decode_tile(job):
    pre_path, tail_path, out_paths, row, laz_dir = job
    sys.path.insert(0, laz_dir)  # job-carried: workers may be spawned
    import laszip  # repository decoder
    t0 = time.time()
    prefix = open(pre_path, "rb").read()
    tail = open(tail_path, "rb").read()
    hdr = lazprefix.parse_header(prefix, laszip)
    reason = lazprefix.check_layout(hdr)
    if reason:
        raise RuntimeError(f"{pre_path}: layout {reason}")
    if hdr["point_count"] != int(row["point_count"]):
        raise RuntimeError(f"{pre_path}: point count not as pinned")
    eb = lazprefix.extra_bytes_descriptors(hdr)[0]
    if ",".join(repr(s) for s in eb["scale"]) != row["normal_scale"]:
        raise RuntimeError(f"{pre_path}: normals scale not as pinned")
    sizes, _used = lazprefix.decode_chunk_table(tail, laszip)
    take = int(row["prefix_chunks"])
    first = sizes[:take]
    if ",".join(map(str, first)) != row["chunk_bytes"]:
        raise RuntimeError(f"{pre_path}: chunk sizes not as pinned")
    pos = hdr["offset_to_point_data"] + 8
    if pos + sum(first) != len(prefix):
        raise RuntimeError(f"{pre_path}: prefix does not end on chunk {take}")
    items = hdr["laszip"]["items"]
    cols = {sid: bytearray() for sid, _ in SERIES}
    lo = [2**31] * 3
    hi = [-2**31] * 3
    norm_hist = collections.Counter()
    classes = collections.Counter()
    for c, (nbytes, npts) in enumerate(zip(first, lazprefix.chunk_points(hdr["point_count"], take))):
        buf = prefix[pos: pos + nbytes] + bytes(16)
        recs, end = laszip.decode_pointwise_chunk(buf, items, RLEN, npts)
        if end != nbytes:
            raise RuntimeError(f"{pre_path}: chunk {c} consumed {end} of {nbytes} bytes")
        recs = bytes(recs)
        if len(recs) != npts * RLEN:
            raise RuntimeError(f"{pre_path}: chunk {c} short")
        for sid, off in SERIES:
            cols[sid] += recs[off::RLEN]
        xs, ys, zs = zip(*XYZ.iter_unpack(recs))
        lo = [min(lo[0], min(xs)), min(lo[1], min(ys)), min(lo[2], min(zs))]
        hi = [max(hi[0], max(xs)), max(hi[1], max(ys)), max(hi[2], max(zs))]
        for a, b, cz in zip(to_signed(recs[26::RLEN]), to_signed(recs[27::RLEN]),
                            to_signed(recs[28::RLEN])):
            norm_hist[a * a + b * b + cz * cz] += 1
        classes.update(recs[15::RLEN])
        pos += nbytes
    count = len(cols[SERIES[0][0]])
    if count != int(row["prefix_points"]):
        raise RuntimeError(f"{pre_path}: decoded {count} points, pinned {row['prefix_points']}")
    for axis in range(3):
        s, o = hdr["scale"][axis], hdr["offset"][axis]
        dmin, dmax = lo[axis] * s + o, hi[axis] * s + o
        if dmin < hdr["min"][axis] - s / 2 or dmax > hdr["max"][axis] + s / 2:
            raise RuntimeError(f"{pre_path}: axis {axis} decoded {dmin}..{dmax} outside header "
                               f"{hdr['min'][axis]}..{hdr['max'][axis]}")
    # norm statistics from the histogram of squared norms
    acc, median_sq = 0, None
    for sq in sorted(norm_hist):
        acc += norm_hist[sq]
        if median_sq is None and acc * 2 >= count:
            median_sq = sq
    in_band = sum(n for sq, n in norm_hist.items() if 124 ** 2 <= sq <= 127.5 ** 2)
    med_norm = math.sqrt(median_sq)
    if not (125.5 <= med_norm <= 127.0) or in_band < 0.99 * count:
        raise RuntimeError(f"{pre_path}: normals are not quantized unit vectors "
                           f"(median norm {med_norm:.2f}, in-band {in_band}/{count})")
    res = {"tile": row["tile"], "campaign": row["campaign"], "points": count,
           "median_norm": round(med_norm, 3), "norm_in_band_share": round(in_band / count, 6),
           "max_norm": round(math.sqrt(max(norm_hist)), 3),
           "classification_counts": {str(k): v for k, v in sorted(classes.items())},
           "series": {}}
    for sid, _off in SERIES:
        payload = bytes(cols[sid])
        vals = to_signed(payload)
        hist = collections.Counter(vals)
        top_value, top_count = hist.most_common(1)[0]
        if len(hist) < MIN_DISTINCT or top_count > MAX_DOMINANT_SHARE * count:
            raise RuntimeError(f"{pre_path}: degenerate {sid} (distinct={len(hist)} top={top_count})")
        h0 = -sum(n / count * math.log2(n / count) for n in hist.values())
        runs = 1 + sum(1 for i in range(1, count) if vals[i] != vals[i - 1])
        tmp = out_paths[sid] + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, out_paths[sid])
        res["series"][sid] = {
            "sha256": hashlib.sha256(payload).hexdigest(),
            "min_value": min(hist), "max_value": max(hist),
            "distinct_values": len(hist), "mode_value": top_value,
            "dominant_share": round(top_count / count, 6),
            "h0_bits": round(h0, 3), "mean_run_length": round(count / runs, 3),
            "negative_share": round(sum(n for v, n in hist.items() if v < 0) / count, 6),
        }
    res["seconds"] = round(time.time() - t0, 1)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--laz-dir", required=True)
    ap.add_argument("--jobs", type=int, default=0)
    a = ap.parse_args()
    laz_dir = os.path.abspath(a.laz_dir)
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sdirs = {sid: os.path.join(root, "samples", DATASET_ID, sid) for sid, _ in SERIES}
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in list(sdirs.values()) + [idir, fdir]:
        os.makedirs(d, exist_ok=True)
    rows = read_sources(a.sources)
    if len({r["tile"] for r in rows}) != len(rows):
        raise SystemExit("duplicate tiles in sources.tsv")
    jobs = []
    for r in rows:
        pre = os.path.join(dl, "prefixes", r["tile"])
        tl = os.path.join(dl, "tails", r["tile"])
        if not os.path.isfile(pre) or os.path.getsize(pre) != int(r["prefix_bytes"]):
            raise SystemExit(f"missing or incomplete download (run download.sh): {pre}")
        if not os.path.isfile(tl) or os.path.getsize(tl) != int(r["tail_bytes"]):
            raise SystemExit(f"missing or incomplete download (run download.sh): {tl}")
        outs = {sid: os.path.join(sdirs[sid], sample_name(r["tile"])) for sid, _ in SERIES}
        jobs.append((pre, tl, outs, r, laz_dir))
    # largest prefixes first for better load balance
    order = sorted(range(len(jobs)), key=lambda i: -int(rows[i]["prefix_points"]))
    n_jobs = a.jobs or min(32, os.cpu_count() or 1)
    t0 = time.time()
    with multiprocessing.Pool(n_jobs) as pool:
        done = pool.map(decode_tile, [jobs[i] for i in order], chunksize=1)
    results = [None] * len(jobs)
    for i, res in zip(order, done):
        results[i] = res
    names = {sample_name(r["tile"]) for r in rows}
    for sid, d in sdirs.items():
        for name in os.listdir(d):
            if name not in names:
                os.remove(os.path.join(d, name))  # stale output
    index_rows = []
    total_values = {sid: 0 for sid, _ in SERIES}
    for r, res in zip(rows, results):
        name = sample_name(r["tile"])
        for sid, off in SERIES:
            s = res["series"][sid]
            total_values[sid] += res["points"]
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": f"samples/{DATASET_ID}/{sid}/{name}",
                "numeric_kind": "int",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": res["points"],
                "value_count": res["points"],
                "min_value": s["min_value"],
                "max_value": s["max_value"],
                "sha256": s["sha256"],
                "record_byte_offset": off,
                "normal_scale": 1 / 127,
                "source_tile": r["tile"],
                "source_campaign": r["campaign"],
                "source_url": r["url"],
                "source_point_count": int(r["point_count"]),
                "prefix_chunks": int(r["prefix_chunks"]),
            })
        print(f"tile {name} {r['campaign']} points={res['points']} norm_med={res['median_norm']} "
              f"in_band={res['norm_in_band_share']} "
              + " ".join(f"{sid.split('_')[3]}:[{res['series'][sid]['min_value']},{res['series'][sid]['max_value']}]"
                         f"H0={res['series'][sid]['h0_bits']} dom={res['series'][sid]['dominant_share']}"
                         for sid, _ in SERIES)
              + f" cls={res['classification_counts']} t={res['seconds']}s", flush=True)
    total_bytes = sum(total_values.values())
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary output {total_bytes} exceeds cap")
    for sid, v in total_values.items():
        if v < 10_000 or len(rows) < 5:
            raise SystemExit(f"floor violated for {sid}: values={v} samples={len(rows)}")
    index_path = os.path.join(idir, "samples.jsonl")
    with open(index_path + ".tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path + ".tmp", index_path)
    stats = {
        "dataset_id": DATASET_ID,
        "sample_count_per_series": len(rows),
        "total_values_per_series": total_values,
        "total_size_bytes": total_bytes,
        "tiles": results,
    }
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(f"samples_per_series={len(rows)} values={total_values} bytes={total_bytes} "
          f"elapsed={time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
