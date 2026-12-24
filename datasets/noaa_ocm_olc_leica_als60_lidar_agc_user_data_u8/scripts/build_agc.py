#!/usr/bin/env python3
"""Build: Leica ALS60 per-pulse AGC codes (LAS User Data byte) from pinned COPC prefixes.

For each sources.tsv row (local files only):
  1. Parse header + VLRs from the prefix (agcprefix.parse_header); require the
     project layout and the pinned point format, record length, point count,
     offsets and header SHA-256.
  2. Decode the chunk table from the tail; its leading prefix_take() chunks
     must equal the pinned prefix_chunks / prefix_points / prefix_bytes, and
     the prefix must end exactly there.
  3. Decode each leading chunk with tools/laz/laszip.py decode_layered_chunk
     (n_points = the chunk's full count, so every layer decoder must consume
     exactly its layer). Decoded X/Y/Z must lie inside the header bounds.
  4. Copy record byte 17 (User Data) of every point, in stored COPC chunk
     order, unchanged into samples/<id>/<series>/<sample_id>.bin (raw uint8).
  5. Field identity + degeneracy: every code in 100..220, <= 64 distinct,
     >= 3 distinct, most common code < 95 % of the sample.
Writes index/<id>/samples.jsonl and filtered/<id>/ingest_stats.json.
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
import agcprefix  # noqa: E402

DATASET_ID = "noaa_ocm_olc_leica_als60_lidar_agc_user_data_u8"
SERIES_ID = "als60_agc_user_data_u8"
MAX_PRIMARY_BYTES = 1_000_000_000
MIN_DISTINCT = 3
MAX_DOMINANT_SHARE = 0.95


class TileError(Exception):
    """Per-tile failure raised inside pool workers (SystemExit would kill the worker
    and hang Pool.map)."""


def read_sources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, l.split("\t"))) for l in lines[1:] if l]


def decode_tile(args):
    pre_path, tail_path, out_path, row, laz_dir = args
    sys.path.insert(0, laz_dir)
    import laszip
    t0 = time.time()
    sid = row["sample_id"]
    prefix = open(pre_path, "rb").read()
    tail = open(tail_path, "rb").read()
    otp = int(row["offset_to_point_data"])
    if len(prefix) != int(row["prefix_bytes"]) or len(tail) != int(row["tail_bytes"]):
        raise TileError(f"{sid}: prefix/tail length not as pinned")
    if hashlib.sha256(prefix[: otp + 8]).hexdigest() != row["header_sha256"]:
        raise TileError(f"{sid}: header block SHA-256 differs from pinned")
    hdr = agcprefix.parse_header(prefix, laszip)
    reason = agcprefix.check_layout(hdr, row["project"])
    if reason:
        raise TileError(f"{sid}: layout {reason}")
    if (hdr["point_format"] != int(row["point_format"])
            or hdr["point_record_length"] != int(row["record_length"])
            or hdr["point_count"] != int(row["point_count"])
            or hdr["offset_to_point_data"] != otp
            or hdr["table_pointer"] != int(row["table_offset"])):
        raise TileError(f"{sid}: header facts not as pinned")
    entries, _ = agcprefix.decode_chunk_table(tail, laszip)
    take = agcprefix.prefix_take(entries)
    lead = entries[:take]
    if (take != int(row["prefix_chunks"]) or sum(c for c, _ in lead) != int(row["prefix_points"])
            or otp + 8 + sum(b for _, b in lead) != len(prefix)):
        raise TileError(f"{sid}: chunk table prefix not as pinned")
    _, items = laszip._check_items(hdr)
    rlen = hdr["point_record_length"]
    sx, sy, sz = hdr["scale"]
    ox, oy, oz = hdr["offset"]
    (xmax, ymax, zmax), (xmin, ymin, zmin) = hdr["max"], hdr["min"]
    eps = 0.011
    lo = (round((xmin - eps - ox) / sx), round((ymin - eps - oy) / sy), round((zmin - eps - oz) / sz))
    hi = (round((xmax + eps - ox) / sx), round((ymax + eps - oy) / sy), round((zmax + eps - oz) / sz))
    xyz = struct.Struct(f"<iii{rlen - 12}x")
    pos = otp + 8
    out = bytearray()
    returns = collections.Counter()
    for count, size in lead:
        rec, end, stored = laszip.decode_layered_chunk(prefix[pos:pos + size] + bytes(64), items,
                                                       rlen, count)
        if stored != count or end > size:
            raise TileError(f"{sid}: chunk at {pos} stores {stored} points / ends at {end}")
        for x, y, z in xyz.iter_unpack(rec):
            if not (lo[0] <= x <= hi[0] and lo[1] <= y <= hi[1] and lo[2] <= z <= hi[2]):
                raise TileError(f"{sid}: decoded point outside header bounds (corrupt decode?)")
        returns.update(rec[14::rlen])
        out += rec[agcprefix.USER_DATA_OFFSET::rlen]
        pos += size
    n = len(out)
    if n != int(row["prefix_points"]):
        raise TileError(f"{sid}: {n} values != {row['prefix_points']}")
    hist = collections.Counter(out)
    bad = agcprefix.agc_problem(list(hist))
    if bad:
        raise TileError(f"{sid}: {bad}")
    mode_value, mode_count = hist.most_common(1)[0]
    if len(hist) < MIN_DISTINCT or mode_count / n >= MAX_DOMINANT_SHARE:
        raise TileError(f"{sid}: degenerate ({len(hist)} codes, mode share {mode_count / n:.3f})")
    runs = 1 + sum(1 for i in range(1, n) if out[i] != out[i - 1])
    h0 = -sum(c / n * math.log2(c / n) for c in hist.values())
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(out)
    os.replace(tmp, out_path)
    # return byte: low nibble return number, high nibble number of returns
    bad_returns = sum(c for b, c in returns.items() if not 1 <= (b & 15) <= (b >> 4) <= 15)
    return {
        "sample_id": sid, "points": n, "sha256": hashlib.sha256(out).hexdigest(),
        "min_value": min(hist), "max_value": max(hist), "distinct_values": len(hist),
        "mode_value": mode_value, "dominant_share": round(mode_count / n, 6),
        "h0_bits": round(h0, 3), "mean_run_length": round(n / runs, 3),
        "invalid_return_bytes": bad_returns, "seconds": round(time.time() - t0, 1),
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
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    rows = read_sources(a.sources)
    if len({r["sample_id"] for r in rows}) != len(rows):
        raise SystemExit("duplicate sample ids in sources.tsv")
    jobs = []
    for r in rows:
        pre = os.path.join(dl, "prefixes", r["sample_id"] + ".copc.laz.prefix")
        tl = os.path.join(dl, "tails", r["sample_id"] + ".copc.laz.tail")
        for p, want in ((pre, r["prefix_bytes"]), (tl, r["tail_bytes"])):
            if not os.path.isfile(p) or os.path.getsize(p) != int(want):
                raise SystemExit(f"missing or incomplete download (run download.sh): {p}")
        jobs.append((pre, tl, os.path.join(sdir, r["sample_id"] + ".bin"), r, laz_dir))
    order = sorted(range(len(jobs)), key=lambda i: -int(rows[i]["prefix_points"]))
    n_jobs = a.jobs or min(72, os.cpu_count() or 1)
    t0 = time.time()
    try:
        with multiprocessing.Pool(n_jobs) as pool:
            done = pool.map(decode_tile, [jobs[i] for i in order], chunksize=1)
    except TileError as exc:
        raise SystemExit(f"build failed: {exc}")
    results = [None] * len(jobs)
    for i, res in zip(order, done):
        results[i] = res
    names = {r["sample_id"] + ".bin" for r in rows}
    for name in os.listdir(sdir):
        if name not in names:
            os.remove(os.path.join(sdir, name))  # stale output
    index_rows = []
    total = 0
    for r, res in zip(rows, results):
        total += res["points"]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{r['sample_id']}.bin",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": res["points"],
            "value_count": res["points"],
            "min_value": res["min_value"],
            "max_value": res["max_value"],
            "distinct_values": res["distinct_values"],
            "sha256": res["sha256"],
            "record_byte_offset": agcprefix.USER_DATA_OFFSET,
            "source_project": r["project"],
            "source_group": r["group"],
            "source_url": r["url"],
            "source_etag": r["etag"],
            "source_point_count": int(r["point_count"]),
            "prefix_chunks": int(r["prefix_chunks"]),
        })
        print(f"tile {r['sample_id']} points={res['points']} range=[{res['min_value']},"
              f"{res['max_value']}] distinct={res['distinct_values']} H0={res['h0_bits']} "
              f"dom={res['dominant_share']} run={res['mean_run_length']} "
              f"bad_ret={res['invalid_return_bytes']} t={res['seconds']}s", flush=True)
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary output {total} exceeds cap")
    sizes = sorted(res["points"] for res in results)
    if total < 10_000 or len(rows) < 5 or sizes[len(sizes) // 2] < 1000:
        raise SystemExit(f"floor violated: values={total} samples={len(rows)}")
    index_path = os.path.join(idir, "samples.jsonl")
    with open(index_path + ".tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path + ".tmp", index_path)
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows),
             "total_values": total, "total_size_bytes": total, "tiles": results}
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(f"samples={len(rows)} values={total} bytes={total} elapsed={time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
