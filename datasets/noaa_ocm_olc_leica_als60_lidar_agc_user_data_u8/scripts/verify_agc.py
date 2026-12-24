#!/usr/bin/env python3
"""Independent verification of the ALS60 AGC (User Data) samples.

Does NOT use agcprefix.py or the build's chunk-slicing path. For each
sources.tsv row:
  1. Rebuild the tile as a SPARSE file of its true size: the downloaded
     prefix at offset 0 and the chunk-table+EVLR tail at table_offset.
  2. Read it through tools/laz/laszip.py read_header / read_chunk_table /
     iter_chunks(max_points = pinned prefix_points); the chunk table entries
     must sum to the header point count and the leading chunks must end
     exactly at prefix_points (so iter_chunks decodes whole chunks and checks
     layer consumption).
  3. Extract User Data with struct ('<17xB{rlen-18}x' per record), compare the
     bytes with the sample file and its index SHA-256.
  4. Same missing-value / field-identity policy as the build: no point is
     dropped, every code in 100..220, <= 64 distinct codes, >= 3 distinct,
     most common code < 95 %.
Then checks index fields, stray files, floors, the 1 GB cap and the
manifest's sample_count / total_size_bytes.
"""
import argparse
import collections
import hashlib
import json
import multiprocessing
import os
import re
import struct
import sys
import tempfile

DATASET_ID = "noaa_ocm_olc_leica_als60_lidar_agc_user_data_u8"
SERIES_ID = "als60_agc_user_data_u8"
BAND = (100, 220)
MAX_DISTINCT = 64
PDRF = {"8788": (6, 30), "6311": (7, 36)}


class TileError(Exception):
    """Per-tile failure raised inside pool workers (SystemExit would kill the worker
    and hang Pool.map)."""


def read_sources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, l.split("\t"))) for l in lines[1:] if l]


def check_tile(args):
    row, root, laz_dir, tmp_dir = args
    sys.path.insert(0, laz_dir)
    import laszip
    sid = row["sample_id"]
    dl = os.path.join(root, "downloads", DATASET_ID)
    prefix = open(os.path.join(dl, "prefixes", sid + ".copc.laz.prefix"), "rb").read()
    tail = open(os.path.join(dl, "tails", sid + ".copc.laz.tail"), "rb").read()
    size, tp = int(row["size_bytes"]), int(row["table_offset"])
    if tp + len(tail) != size or len(prefix) > tp:
        raise TileError(f"{sid}: prefix/tail do not fit the pinned file size")
    fd, sparse = tempfile.mkstemp(prefix=sid + ".", suffix=".copc.laz", dir=tmp_dir)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.truncate(size)
            fh.seek(0)
            fh.write(prefix)
            fh.seek(tp)
            fh.write(tail)
        hdr = laszip.read_header(sparse)
        pf, rlen = PDRF[row["project"]]
        if (hdr["version"], hdr["point_format"], hdr["point_record_length"]) != ("1.4", pf, rlen):
            raise TileError(f"{sid}: not LAS 1.4 PDRF {pf} / {rlen}-byte records")
        if hdr["point_count"] != int(row["point_count"]):
            raise TileError(f"{sid}: point count {hdr['point_count']} != pinned")
        with open(sparse, "rb") as fh:
            table = laszip.read_chunk_table(fh, hdr)
        entries = table["entries"]
        if not entries or table["table_offset"] != tp:
            raise TileError(f"{sid}: chunk table unusable ({table['note']})")
        if sum(c for c, _ in entries) != hdr["point_count"]:
            raise TileError(f"{sid}: chunk table points != header point count")
        want = int(row["prefix_points"])
        k = int(row["prefix_chunks"])
        if sum(c for c, _ in entries[:k]) != want or \
                table["chunks_start"] + sum(b for _, b in entries[:k]) != len(prefix):
            raise TileError(f"{sid}: leading {k} chunks do not end at the prefix end")
        unpack = struct.Struct(f"<17xB{rlen - 18}x").iter_unpack
        ud = bytearray()
        nchunks = 0
        for _, n, records in laszip.iter_chunks(sparse, max_points=want, header=hdr):
            ud.extend(v for (v,) in unpack(records))
            nchunks += 1
        if nchunks != k or len(ud) != want:
            raise TileError(f"{sid}: decoded {len(ud)} points in {nchunks} chunks")
    finally:
        os.remove(sparse)
    sample = os.path.join(root, "samples", DATASET_ID, SERIES_ID, sid + ".bin")
    data = open(sample, "rb").read()
    if data != bytes(ud):
        raise TileError(f"{sid}: sample bytes differ from an independent decode")
    hist = collections.Counter(data)
    lo, hi = min(hist), max(hist)
    if lo < BAND[0] or hi > BAND[1] or len(hist) > MAX_DISTINCT:
        raise TileError(f"{sid}: User Data {lo}..{hi} / {len(hist)} codes is not an AGC field")
    top = hist.most_common(1)[0][1]
    if len(hist) < 3 or top / len(data) >= 0.95:
        raise TileError(f"{sid}: degenerate sample")
    return sid, len(data), hashlib.sha256(data).hexdigest(), lo, hi, len(hist)


def manifest_counts(path):
    text = open(path, encoding="utf-8").read()
    block = text[text.index(f'id = "{SERIES_ID}"'):]
    sc = int(re.search(r"^sample_count = (\d+)", block, re.M).group(1))
    tb = int(re.search(r"^total_size_bytes = (\d+)", block, re.M).group(1))
    return sc, tb


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--laz-dir", required=True)
    ap.add_argument("--jobs", type=int, default=0)
    a = ap.parse_args()
    root = a.data_root
    rows = read_sources(a.sources)
    tmp_dir = os.path.join(root, "filtered", DATASET_ID, "verify_sparse")
    os.makedirs(tmp_dir, exist_ok=True)
    n_jobs = a.jobs or min(72, os.cpu_count() or 1)
    order = sorted(rows, key=lambda r: -int(r["prefix_points"]))
    try:
        with multiprocessing.Pool(n_jobs) as pool:
            res = pool.map(check_tile,
                           [(r, root, os.path.abspath(a.laz_dir), tmp_dir) for r in order],
                           chunksize=1)
    except TileError as exc:
        raise SystemExit(f"verify failed: {exc}")
    finally:
        for name in os.listdir(tmp_dir):
            os.remove(os.path.join(tmp_dir, name))
        os.rmdir(tmp_dir)
    by_sid = {r[0]: r for r in res}
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(index_path, encoding="utf-8") if l.strip()]
    if len(index) != len(rows):
        raise SystemExit(f"index has {len(index)} rows, expected {len(rows)}")
    want_names = set()
    total = 0
    for r, ix in zip(rows, index):
        sid, n, sha, lo, hi, nd = by_sid[r["sample_id"]]
        path = f"samples/{DATASET_ID}/{SERIES_ID}/{sid}.bin"
        want_names.add(sid + ".bin")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": path,
                  "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                  "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
                  "min_value": lo, "max_value": hi, "distinct_values": nd, "sha256": sha}
        for key, val in expect.items():
            if ix.get(key) != val:
                raise SystemExit(f"{sid}: index field {key}={ix.get(key)!r}, expected {val!r}")
        if os.path.getsize(os.path.join(root, path)) != n:
            raise SystemExit(f"{sid}: sample size mismatch")
        total += n
        print(f"ok {sid} values={n} range={lo}..{hi} distinct={nd}", flush=True)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    stray = set(os.listdir(sdir)) - want_names
    if stray:
        raise SystemExit(f"stray files in {sdir}: {sorted(stray)[:5]}")
    sizes = sorted(r[1] for r in res)
    if total < 10_000 or len(rows) < 5 or sizes[len(sizes) // 2] < 1000:
        raise SystemExit("acceptance floor not met")
    if total > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    sc, tb = manifest_counts(a.manifest)
    if (sc, tb) != (len(rows), total):
        raise SystemExit(f"manifest sample_count/total_size_bytes {sc}/{tb} != realized "
                         f"{len(rows)}/{total}")
    print(f"verify ok samples={len(rows)} values={total} bytes={total}")


if __name__ == "__main__":
    main()
