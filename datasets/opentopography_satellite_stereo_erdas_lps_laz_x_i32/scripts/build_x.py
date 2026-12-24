#!/usr/bin/env python3
"""Build: decode each pinned file prefix and emit its stored LAS X codes.

For every file in sources.tsv (local files downloads/<id>/prefixes/<file>
and downloads/<id>/tails/<file>):
  * parse the LAS header / LASzip VLR from the prefix and require the common
    layout (lazprefix.check_layout: generating_software 'ERDAS IMAGINE*',
    X/Y scale 0.001, PDRF 0 or 2 with 20/26-byte records, LAS 1.2/1.3,
    LASzip compressor 2 with fixed 50,000-point chunks, POINT10 v2 [+ RGB12
    v2]) and the pinned LAS version, point count, X offset and X bounds;
  * decode the chunk table from the tail; its first 40 sizes must equal the
    pinned chunk_bytes and the prefix must end exactly after chunk 40;
  * decode the 40 chunks back to back with tools/laz/laszip.py
    decode_pointwise_chunk (50,000 points each); the arithmetic decoder must
    consume exactly each chunk's table length;
  * take bytes 0..3 of every record (LAS X, signed int32 LE, the first field
    of PDRF 0 and 2 alike; easting in metres = X * 0.001 + the header X
    offset) in stored file order. No scale, offset or re-sorting;
  * integrity: decoded X/Y/Z after scale+offset inside the header bounds
    (half a scale step slack); >= 64 distinct codes; no code above 50 %;
    the prefix must not be sorted by X or Y (share of non-decreasing steps
    <= 0.99), which would mean a re-sorted product rather than the native
    ERDAS export order.
Series assignment is by the header LAS version, which separates the two
ERDAS export variants (point-order regimes): LAS 1.3 -> SERIES_13,
LAS 1.2 -> SERIES_12. One raw little-endian int32 sample per file. No
missing values exist (X is a required field); any decode/integrity failure
fails the build.
"""
import argparse
import array
import collections
import hashlib
import json
import multiprocessing
import os
import statistics
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lazprefix  # noqa: E402

DATASET_ID = "opentopography_satellite_stereo_erdas_lps_laz_x_i32"
SERIES_BY_VERSION = {
    "1.3": "satstereo_erdas_las13_x_code_i32",
    "1.2": "satstereo_erdas_las12_x_code_i32",
}
NPTS = lazprefix.NPTS
MAX_DOMINANT_SHARE = 0.5
MIN_DISTINCT = 64
MAX_SORTED_SHARE = 0.99
MAX_PRIMARY_BYTES = 1_000_000_000


def read_sources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, l.split("\t"))) for l in lines[1:]]


def sample_name(name):
    return name.rsplit(".", 1)[0] + ".bin"


def decode_file(job):
    pre_path, tail_path, out_path, row, laz_dir = job
    sys.path.insert(0, laz_dir)  # job-carried: workers may be spawned
    import laszip  # repository decoder
    t0 = time.time()
    prefix = open(pre_path, "rb").read()
    tail = open(tail_path, "rb").read()
    hdr = lazprefix.parse_header(prefix, laszip)
    reason = lazprefix.check_layout(hdr)
    if reason or not hdr["compressed"]:
        raise RuntimeError(f"{pre_path}: layout {reason or 'not compressed'}")
    rlen = hdr["point_record_length"]
    if (hdr["version"], hdr["point_format"], rlen) != \
            (row["las_version"], int(row["point_format"]), int(row["record_length"])):
        raise RuntimeError(f"{pre_path}: LAS version / point format not as pinned")
    if hdr["point_count"] != int(row["point_count"]) or repr(hdr["offset"][0]) != row["x_offset"]:
        raise RuntimeError(f"{pre_path}: point count / X offset not as pinned")
    if (repr(hdr["min"][0]), repr(hdr["max"][0])) != (row["x_min"], row["x_max"]):
        raise RuntimeError(f"{pre_path}: header X bounds not as pinned")
    sizes, _used = lazprefix.decode_chunk_table(tail, laszip)
    first = sizes[: lazprefix.N_CHUNKS]
    if ",".join(map(str, first)) != row["chunk_bytes"]:
        raise RuntimeError(f"{pre_path}: chunk sizes not as pinned")
    pos = hdr["offset_to_point_data"] + 8
    if pos + sum(first) != len(prefix):
        raise RuntimeError(f"{pre_path}: prefix does not end on chunk {lazprefix.N_CHUNKS}")
    items = hdr["laszip"]["items"]
    xyz = struct.Struct(f"<iii{rlen - 12}x")
    payload = bytearray()
    ys = array.array("i")
    lo = [2**31] * 3
    hi = [-2**31] * 3
    for c, nbytes in enumerate(first):
        buf = prefix[pos: pos + nbytes] + bytes(16)
        recs, end = laszip.decode_pointwise_chunk(buf, items, rlen, lazprefix.CHUNK_POINTS)
        if end != nbytes:
            raise RuntimeError(f"{pre_path}: chunk {c} consumed {end} of {nbytes} bytes")
        recs = bytes(recs)
        if len(recs) != lazprefix.CHUNK_POINTS * rlen:
            raise RuntimeError(f"{pre_path}: chunk {c} short")
        part = bytearray(4 * lazprefix.CHUNK_POINTS)
        for b in range(4):
            part[b::4] = recs[b::rlen]
        payload += part
        cx, cy, cz = zip(*xyz.iter_unpack(recs))
        ys.extend(cy)
        lo = [min(lo[0], min(cx)), min(lo[1], min(cy)), min(lo[2], min(cz))]
        hi = [max(hi[0], max(cx)), max(hi[1], max(cy)), max(hi[2], max(cz))]
        pos += nbytes
    count = len(payload) // 4
    if count != NPTS:
        raise RuntimeError(f"{pre_path}: decoded {count} points")
    for axis in range(3):
        s, o = hdr["scale"][axis], hdr["offset"][axis]
        dmin, dmax = lo[axis] * s + o, hi[axis] * s + o
        if dmin < hdr["min"][axis] - s / 2 or dmax > hdr["max"][axis] + s / 2:
            raise RuntimeError(f"{pre_path}: axis {axis} decoded {dmin}..{dmax} outside header "
                               f"{hdr['min'][axis]}..{hdr['max'][axis]}")
    vals = array.array("i")
    vals.frombytes(bytes(payload))
    if sys.byteorder != "little":
        vals.byteswap()
    dx = [b - a for a, b in zip(vals, vals[1:])]
    dy = [b - a for a, b in zip(ys, ys[1:])]
    x_nondecr = sum(1 for d in dx if d >= 0) / len(dx)
    y_nondecr = sum(1 for d in dy if d >= 0) / len(dy)
    if max(x_nondecr, y_nondecr, 1 - x_nondecr, 1 - y_nondecr) > MAX_SORTED_SHARE:
        raise RuntimeError(f"{pre_path}: prefix is sorted (X non-decreasing {x_nondecr:.4f}, "
                           f"Y {y_nondecr:.4f}); not the native export order")
    hist = collections.Counter(vals)
    top_value, top_count = hist.most_common(1)[0]
    if len(hist) < MIN_DISTINCT or top_count > MAX_DOMINANT_SHARE * count:
        raise RuntimeError(f"{pre_path}: degenerate X (distinct={len(hist)} top={top_count})")
    runs = 1 + sum(1 for d in dx if d != 0)
    adx = [abs(d) for d in dx]
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(payload)
    os.replace(tmp, out_path)
    s, o = hdr["scale"][0], hdr["offset"][0]
    return {
        "file": row["file"],
        "series_id": SERIES_BY_VERSION[hdr["version"]],
        "las_version": hdr["version"],
        "point_format": hdr["point_format"],
        "generating_software": lazprefix.software(hdr),
        "points": count,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "min_value": min(hist),
        "max_value": max(hist),
        "distinct_values": len(hist),
        "dominant_share": round(top_count / count, 6),
        "mean_run_length": round(count / runs, 3),
        "x_nondecreasing_share": round(x_nondecr, 4),
        "y_nondecreasing_share": round(y_nondecr, 4),
        "median_abs_dx_codes": statistics.median(adx),
        "p90_abs_dx_codes": sorted(adx)[int(0.9 * len(adx))],
        "top_dx_codes": collections.Counter(dx).most_common(4),
        "easting_min_m": round(min(hist) * s + o, 3),
        "easting_max_m": round(max(hist) * s + o, 3),
        "x_offset": o,
        "x_scale": s,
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
    dl = os.path.join(root, "downloads", DATASET_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    sroot = os.path.join(root, "samples", DATASET_ID)
    for d in [idir, fdir] + [os.path.join(sroot, s) for s in SERIES_BY_VERSION.values()]:
        os.makedirs(d, exist_ok=True)
    rows = read_sources(a.sources)
    if len({r["file"] for r in rows}) != len(rows):
        raise SystemExit("duplicate files in sources.tsv")
    jobs = []
    for r in rows:
        if r["las_version"] not in SERIES_BY_VERSION:
            raise SystemExit(f"{r['file']}: LAS version {r['las_version']} has no series")
        pre = os.path.join(dl, "prefixes", r["file"])
        tl = os.path.join(dl, "tails", r["file"])
        if not os.path.isfile(pre) or os.path.getsize(pre) != int(r["prefix_bytes"]):
            raise SystemExit(f"missing or incomplete download (run download.sh): {pre}")
        if not os.path.isfile(tl) or os.path.getsize(tl) != int(r["tail_bytes"]):
            raise SystemExit(f"missing or incomplete download (run download.sh): {tl}")
        out = os.path.join(sroot, SERIES_BY_VERSION[r["las_version"]], sample_name(r["file"]))
        jobs.append((pre, tl, out, r, laz_dir))
    n_jobs = a.jobs or min(16, os.cpu_count() or 1)
    t0 = time.time()
    with multiprocessing.Pool(n_jobs) as pool:
        results = pool.map(decode_file, jobs, chunksize=1)
    kept = {(res["series_id"], sample_name(res["file"])) for res in results}
    for sid in SERIES_BY_VERSION.values():
        for name in os.listdir(os.path.join(sroot, sid)):
            if (sid, name) not in kept:
                os.remove(os.path.join(sroot, sid, name))  # stale output
    index_rows = []
    per_series = collections.defaultdict(lambda: {"samples": 0, "values": 0})
    for r, res in sorted(zip(rows, results), key=lambda t: (t[1]["series_id"], t[0]["file"])):
        sid = res["series_id"]
        name = sample_name(r["file"])
        per_series[sid]["samples"] += 1
        per_series[sid]["values"] += res["points"]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": sid,
            "sample_path": f"samples/{DATASET_ID}/{sid}/{name}",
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
            "source_file": r["file"],
            "source_url": r["url"],
            "source_doi": r["doi"],
            "source_las_version": r["las_version"],
            "source_point_count": int(r["point_count"]),
            "prefix_chunks": lazprefix.N_CHUNKS,
        })
        print(f"{sid} {name} pts={res['points']} distinct={res['distinct_values']} "
              f"codes={res['min_value']}..{res['max_value']} easting_m={res['easting_min_m']}.."
              f"{res['easting_max_m']} dominant={res['dominant_share']} "
              f"x_nondecr={res['x_nondecreasing_share']} y_nondecr={res['y_nondecreasing_share']} "
              f"med|dx|={res['median_abs_dx_codes']} top_dx={res['top_dx_codes'][:2]} "
              f"t={res['seconds']}s", flush=True)
    total_values = sum(v["values"] for v in per_series.values())
    total_bytes = total_values * 4
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary output {total_bytes} exceeds cap")
    for sid in SERIES_BY_VERSION.values():
        if per_series[sid]["samples"] < 5 or per_series[sid]["values"] < 10_000:
            raise SystemExit(f"floor violated for {sid}: {dict(per_series[sid])}")
    index_path = os.path.join(idir, "samples.jsonl")
    with open(index_path + ".tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path + ".tmp", index_path)
    stats = {
        "dataset_id": DATASET_ID,
        "series": {sid: dict(v, total_size_bytes=4 * v["values"]) for sid, v in per_series.items()},
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "files": sorted(results, key=lambda r: (r["series_id"], r["file"])),
    }
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    for sid, v in sorted(per_series.items()):
        print(f"series {sid} samples={v['samples']} values={v['values']} bytes={4 * v['values']}")
    print(f"total samples={len(index_rows)} values={total_values} bytes={total_bytes} "
          f"elapsed={time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
