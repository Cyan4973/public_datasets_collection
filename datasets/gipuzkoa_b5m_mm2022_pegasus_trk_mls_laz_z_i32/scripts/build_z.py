#!/usr/bin/env python3
"""Build: decode each pinned b5m 2022 mobile-mapping LAZ tile, emit its Z codes.

For every tile in sources.tsv (local file downloads/<id>/tiles/<member>, the
inflated zip member written by download.sh):
  * decode all LASzip chunks with the repository decoder tools/laz/laszip.py
    (LAS 1.2, compressor 2 point-wise chunked, chunk 50,000, items POINT10 v2 +
    GPSTIME11 v2 + RGB12 v2 = point data record format 3, 34-byte records);
  * take bytes 8..11 of every record (the LAS Z field, a signed 32-bit
    little-endian integer code; ellipsoidal height in metres = Z * 0.001,
    Z offset 0) in stored file order. No scale or offset is applied, nothing
    is sorted, filtered or concatenated;
  * integrity checks against the LAS header: decoded point count equals the
    header and the pinned count; the 5 legacy points-by-return counts (return
    number = bits 0..2 of byte 14); decoded X/Y/Z inside the header bounds
    (half a scale step slack); header min/max Z equal to the pins;
  * per sample: at least 64 distinct values and no value above 50 % of points;
  * write the Z codes unchanged as raw little-endian int32, one sample per
    tile.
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

DATASET_ID = "gipuzkoa_b5m_mm2022_pegasus_trk_mls_laz_z_i32"
SERIES_ID = "b5m_mm2022_mls_z_code_i32"
RLEN = 34
Z_OFFSET = 8
CLASS_OFFSET = 15
MAX_DOMINANT_SHARE = 0.5
MIN_DISTINCT = 64
MAX_PRIMARY_BYTES = 1_000_000_000
XYZ = struct.Struct("<iii22x")


def read_sources(path):
    rows = []
    for line in open(path, encoding="utf-8").read().splitlines()[1:]:
        f = line.split("\t")
        rows.append({"zip": f[0], "member": f[1], "crc32": f[2], "compressed_size": int(f[3]),
                     "size": int(f[4]), "point_count": int(f[8]), "min_z": float(f[9]),
                     "max_z": float(f[10]), "url": f[11]})
    return rows


def sample_name(member):
    return member.replace(".laz", ".bin")


def decode_tile(job):
    path, out_path, pinned_count, pin_min_z, pin_max_z, laz_dir = job
    sys.path.insert(0, laz_dir)  # job-carried: workers may be spawned, not forked
    import laszip  # repository decoder
    t0 = time.time()
    hdr = laszip.read_header(path)
    lz = hdr.get("laszip") or {}
    items = [(i["name"], i["version"]) for i in lz.get("items", [])]
    if (hdr["version"], hdr["point_format"], hdr["point_record_length"]) != ("1.2", 3, RLEN):
        raise RuntimeError(f"{path}: unexpected LAS layout {hdr['version']} "
                           f"pf{hdr['point_format']} rl{hdr['point_record_length']}")
    if lz.get("compressor") != 2 or items != [("POINT10", 2), ("GPSTIME11", 2), ("RGB12", 2)]:
        raise RuntimeError(f"{path}: unexpected LASzip setup {lz.get('compressor')} {items}")
    if hdr["point_count"] != pinned_count:
        raise RuntimeError(f"{path}: header count {hdr['point_count']} != pinned {pinned_count}")
    if tuple(hdr["scale"]) != (0.001, 0.001, 0.001) or hdr["offset"][2] != 0.0:
        raise RuntimeError(f"{path}: scale {hdr['scale']} / Z offset {hdr['offset'][2]} unexpected")
    if (hdr["min"][2], hdr["max"][2]) != (pin_min_z, pin_max_z):
        raise RuntimeError(f"{path}: header Z bounds {hdr['min'][2]}..{hdr['max'][2]} not as pinned")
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
            returns[b & 0x07] += c
        for b, c in collections.Counter(recs[CLASS_OFFSET::RLEN]).items():
            classes[b & 0x1F] += c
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
        raise RuntimeError(f"{path}: only {len(hist)} distinct Z codes")
    if top_count > MAX_DOMINANT_SHARE * count:
        raise RuntimeError(f"{path}: Z code {top_value} covers {top_count}/{count} points")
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
        "dominant_value": top_value,
        "dominant_share": round(top_count / count, 6),
        "height_min_m": round(min(hist) * 0.001, 3),
        "height_max_m": round(max(hist) * 0.001, 3),
        "x_offset": hdr["offset"][0],
        "y_offset": hdr["offset"][1],
        "bounds_x": [hdr["min"][0], hdr["max"][0]],
        "bounds_y": [hdr["min"][1], hdr["max"][1]],
        "classes": {str(k): classes[k] for k in sorted(classes)},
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
    expected = {sample_name(r["member"]) for r in rows}
    if len(expected) != len(rows):
        raise SystemExit("duplicate members in sources.tsv")
    for name in os.listdir(sdir):
        if name not in expected:
            os.remove(os.path.join(sdir, name))  # stale output from an earlier build
    jobs = []
    for r in rows:
        src = os.path.join(dl, r["member"])
        if not os.path.isfile(src) or os.path.getsize(src) != r["size"]:
            raise SystemExit(f"missing or incomplete download (run download.sh): {src}")
        jobs.append((src, os.path.join(sdir, sample_name(r["member"])), r["point_count"],
                     r["min_z"], r["max_z"], laz_dir))
    n_jobs = a.jobs or min(32, os.cpu_count() or 1)
    t0 = time.time()
    order = sorted(range(len(jobs)), key=lambda i: -rows[i]["point_count"])  # largest first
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
        name = sample_name(r["member"])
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
            "z_scale": 0.001,
            "z_offset": 0.0,
            "source_zip": r["zip"],
            "source_member": r["member"],
            "source_member_crc32": r["crc32"],
            "source_url": r["url"],
        })
        per_tile.append({"member": r["member"], **res})
        print(f"tile {r['member']} points={res['points']} chunks={res['chunks']} "
              f"distinct={res['distinct_values']} codes={res['min_value']}..{res['max_value']} "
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
