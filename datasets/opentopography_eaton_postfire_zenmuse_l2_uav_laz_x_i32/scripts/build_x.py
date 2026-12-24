#!/usr/bin/env python3
"""Build: decode each pinned survey prefix and emit its stored LAS X codes.

For every survey in sources.tsv (local files downloads/<id>/prefixes/<survey>
and downloads/<id>/tails/<survey>):
  * parse the LAS header / LASzip VLR from the prefix and require the
    survey-wide layout (LAS 1.3, compressed PDRF 3, 34-byte records, scale
    0.0001, compressor 2, 50,000-point chunks, POINT10/GPSTIME11/RGB12 v2) and
    the pinned point count, X offset and X bounds;
  * decode the chunk table from the tail; its first 10 sizes must equal the
    pinned chunk_bytes and the prefix must end exactly after chunk 10;
  * decode the 10 chunks back to back with tools/laz/laszip.py
    decode_pointwise_chunk (50,000 points each); the arithmetic decoder must
    consume exactly each chunk's table length;
  * take bytes 0..3 of every 34-byte PDRF-3 record (LAS X, signed int32 LE;
    easting in metres = X * 0.0001 + the header X offset, EPSG:6340) in stored
    file order. No scale, offset or re-sorting;
  * integrity: decoded X/Y/Z after scale+offset inside the header bounds
    (half a scale step slack); >= 64 distinct codes; no code above 50 %;
  * point-order regime rule (deterministic, content-based): a survey whose
    500,000-point prefix holds no point with return number > 1 is excluded.
    Such files are DJI Terra exports in return-major order (all first returns
    written before later returns, strictly GPS-time monotone, user data =
    scan angle); the kept regime is the multi-return interleaved export order
    that the other files share. Excluded surveys are listed in
    ingest_stats.json and get no sample.
One raw little-endian int32 sample per kept survey. No missing values exist
(X is a required PDRF-3 field); any decode/integrity failure fails the build.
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lazprefix  # noqa: E402

DATASET_ID = "opentopography_eaton_postfire_zenmuse_l2_uav_laz_x_i32"
SERIES_ID = "eaton_uav_lidar_x_code_i32"
RLEN = lazprefix.RLEN
NPTS = lazprefix.N_CHUNKS * lazprefix.CHUNK_POINTS
MAX_DOMINANT_SHARE = 0.5
MIN_DISTINCT = 64
MAX_PRIMARY_BYTES = 1_000_000_000
XYZ = struct.Struct("<iii22x")
GPS = struct.Struct("<20xd6x")


def read_sources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, l.split("\t"))) for l in lines[1:]]


def sample_name(survey):
    return survey[: -len(".laz")] + ".bin"


def decode_survey(job):
    pre_path, tail_path, out_path, row, laz_dir = job
    sys.path.insert(0, laz_dir)  # job-carried: workers may be spawned
    import laszip  # repository decoder
    t0 = time.time()
    prefix = open(pre_path, "rb").read()
    tail = open(tail_path, "rb").read()
    hdr = lazprefix.parse_header(prefix, laszip)
    reason = lazprefix.check_layout(hdr)
    if reason:
        raise RuntimeError(f"{pre_path}: layout {reason}")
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
    payload = bytearray()
    lo = [2**31] * 3
    hi = [-2**31] * 3
    max_return = 0
    returns = collections.Counter()
    gps = []
    user_eq_angle = 0
    for c, nbytes in enumerate(first):
        buf = prefix[pos: pos + nbytes] + bytes(16)
        recs, end = laszip.decode_pointwise_chunk(buf, items, RLEN, lazprefix.CHUNK_POINTS)
        if end != nbytes:
            raise RuntimeError(f"{pre_path}: chunk {c} consumed {end} of {nbytes} bytes")
        recs = bytes(recs)
        if len(recs) != lazprefix.CHUNK_POINTS * RLEN:
            raise RuntimeError(f"{pre_path}: chunk {c} short")
        part = bytearray(4 * lazprefix.CHUNK_POINTS)
        for b in range(4):
            part[b::4] = recs[b::RLEN]
        payload += part
        xs, ys, zs = zip(*XYZ.iter_unpack(recs))
        lo = [min(lo[0], min(xs)), min(lo[1], min(ys)), min(lo[2], min(zs))]
        hi = [max(hi[0], max(xs)), max(hi[1], max(ys)), max(hi[2], max(zs))]
        for fl, cnt in collections.Counter(recs[14::RLEN]).items():
            returns[fl & 7] += cnt
        user_eq_angle += sum(1 for a, u in zip(recs[16::RLEN], recs[17::RLEN]) if a == u)
        gps.extend(t for (t,) in GPS.iter_unpack(recs))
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
    max_return = max(r for r, n in returns.items() if n)
    dts = [b - a for a, b in zip(gps, gps[1:])]
    order = {
        "max_return_number": max_return,
        "return_counts": {str(k): v for k, v in sorted(returns.items())},
        "gps_nondecreasing_share": round(sum(1 for d in dts if d >= 0) / len(dts), 4),
        "gps_backsteps_over_1s": sum(1 for d in dts if d < -1.0),
        "gps_span_s": round(max(gps) - min(gps), 3),
        "gps_first_to_last_s": round(gps[-1] - gps[0], 3),
        "user_data_equals_scan_angle_share": round(user_eq_angle / count, 4),
    }
    base = {"survey": row["survey"], "order": order, "seconds": round(time.time() - t0, 1)}
    if max_return <= 1:
        base["excluded"] = "return_major_export_order (no return number > 1 in the prefix)"
        return base
    vals = array.array("i")
    vals.frombytes(bytes(payload))
    if sys.byteorder != "little":
        vals.byteswap()
    hist = collections.Counter(vals)
    top_value, top_count = hist.most_common(1)[0]
    if len(hist) < MIN_DISTINCT or top_count > MAX_DOMINANT_SHARE * count:
        raise RuntimeError(f"{pre_path}: degenerate X (distinct={len(hist)} top={top_count})")
    runs = 1 + sum(1 for i in range(1, count) if vals[i] != vals[i - 1])
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(payload)
    os.replace(tmp, out_path)
    s, o = hdr["scale"][0], hdr["offset"][0]
    base.update({
        "points": count,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "min_value": min(hist),
        "max_value": max(hist),
        "distinct_values": len(hist),
        "dominant_share": round(top_count / count, 6),
        "mean_run_length": round(count / runs, 3),
        "easting_min_m": round(min(hist) * s + o, 4),
        "easting_max_m": round(max(hist) * s + o, 4),
        "x_offset": o,
        "x_scale": s,
    })
    return base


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
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    rows = read_sources(a.sources)
    if len({r["survey"] for r in rows}) != len(rows):
        raise SystemExit("duplicate surveys in sources.tsv")
    jobs = []
    for r in rows:
        pre = os.path.join(dl, "prefixes", r["survey"])
        tl = os.path.join(dl, "tails", r["survey"])
        if not os.path.isfile(pre) or os.path.getsize(pre) != int(r["prefix_bytes"]):
            raise SystemExit(f"missing or incomplete download (run download.sh): {pre}")
        if not os.path.isfile(tl) or os.path.getsize(tl) != int(r["tail_bytes"]):
            raise SystemExit(f"missing or incomplete download (run download.sh): {tl}")
        jobs.append((pre, tl, os.path.join(sdir, sample_name(r["survey"])), r, laz_dir))
    n_jobs = a.jobs or min(16, os.cpu_count() or 1)
    t0 = time.time()
    with multiprocessing.Pool(n_jobs) as pool:
        results = pool.map(decode_survey, jobs, chunksize=1)
    kept_names = {sample_name(res["survey"]) for res in results if "excluded" not in res}
    for name in os.listdir(sdir):
        if name not in kept_names:
            os.remove(os.path.join(sdir, name))  # stale or excluded output
    index_rows, per_survey, excluded = [], [], []
    total_values = 0
    for r, res in zip(rows, results):
        o = res["order"]
        if "excluded" in res:
            excluded.append(res)
            print(f"EXCLUDED {r['survey']} {res['excluded']} gps_nondecr={o['gps_nondecreasing_share']} "
                  f"user=angle={o['user_data_equals_scan_angle_share']}", flush=True)
            continue
        name = sample_name(r["survey"])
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
            "source_survey": r["survey"],
            "source_url": r["url"],
            "source_point_count": int(r["point_count"]),
            "prefix_chunks": lazprefix.N_CHUNKS,
        })
        per_survey.append(res)
        print(f"survey {name} points={res['points']} distinct={res['distinct_values']} "
              f"codes={res['min_value']}..{res['max_value']} easting_m={res['easting_min_m']}.."
              f"{res['easting_max_m']} dominant={res['dominant_share']} run={res['mean_run_length']} "
              f"gps_nondecr={o['gps_nondecreasing_share']} gps_span={o['gps_span_s']}s "
              f"max_ret={o['max_return_number']} t={res['seconds']}s", flush=True)
    total_bytes = total_values * 4
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary output {total_bytes} exceeds cap")
    if total_values < 10_000 or len(index_rows) < 5:
        raise SystemExit(f"floor violated: values={total_values} samples={len(index_rows)}")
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
        "excluded_count": len(excluded),
        "excluded": excluded,
        "max_dominant_share": max(s["dominant_share"] for s in per_survey),
        "surveys": per_survey,
    }
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(f"samples={len(index_rows)} excluded={len(excluded)} values={total_values} "
          f"bytes={total_bytes} max_dominant_share={stats['max_dominant_share']} "
          f"elapsed={time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
