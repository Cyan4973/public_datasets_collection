#!/usr/bin/env python3
"""Pure-stdlib OSM PBF DenseNodes latitude/longitude extractor (build side).

Subcommands
  selftest                      synthetic round-trip of the protobuf reader
  inspect   PBF...              structural validation used by download.sh
  build     --plan ... --download-dir ... --samples-dir ... --index ... --stats ...

File layout (OSM PBF, https://wiki.openstreetmap.org/wiki/PBF_Format):
  repeat { int32 BE header_len ; BlobHeader ; Blob }
  BlobHeader: 1 type (string), 2 indexdata (bytes), 3 datasize (int32)
  Blob: 1 raw, 2 raw_size, 3 zlib_data, 4 lzma_data, 5 bzip2 (obsolete), 6 lz4_data, 7 zstd_data
  HeaderBlock: 4 required_features, 5 optional_features, 16 writingprogram,
               17 source, 32 osmosis_replication_timestamp, 33 seq, 34 base_url
  PrimitiveBlock: 1 stringtable, 2 primitivegroup*, 17 granularity (=100),
                  18 date_granularity, 19 lat_offset (=0), 20 lon_offset (=0)
  PrimitiveGroup: 1 node*, 2 dense, 3 way*, 4 relation*, 5 changeset*
  DenseNodes: 1 id (packed sint64, delta), 5 denseinfo, 8 lat (packed sint64,
              delta), 9 lon (packed sint64, delta), 10 keys_vals (packed int32)

With granularity 100 and offsets 0, degrees = 1e-7 * stored integer, so the
delta-accumulated lat/lon integers are emitted unchanged as int32.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import zlib
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "geofabrik_osm_densenode_latlon_e7_i32"
LAT_SERIES = "osm_densenode_lat_e7_i32"
LON_SERIES = "osm_densenode_lon_e7_i32"
LAT_LIMIT = 900_000_000
LON_LIMIT = 1_800_000_000
MAX_HEADER = 64 * 1024
MAX_BLOB = 32 * 1024 * 1024
MAX_RAW = 64 * 1024 * 1024
ALLOWED_REQUIRED = {"OsmSchema-V0.6", "DenseNodes"}


class PbfError(Exception):
    pass


# ---------------------------------------------------------------- protobuf --

def read_varint(buf, i):
    b = buf[i]
    i += 1
    if b < 0x80:
        return b, i
    v = b & 0x7F
    shift = 7
    while True:
        b = buf[i]
        i += 1
        v |= (b & 0x7F) << shift
        if b < 0x80:
            return v, i
        shift += 7
        if shift > 63:
            raise PbfError("varint too long")


def iter_fields(buf):
    """Yield (field_number, wire_type, value) where value is int or memoryview."""
    i = 0
    n = len(buf)
    while i < n:
        key, i = read_varint(buf, i)
        fn = key >> 3
        wt = key & 7
        if fn == 0:
            raise PbfError("field number 0")
        if wt == 0:
            v, i = read_varint(buf, i)
        elif wt == 2:
            ln, i = read_varint(buf, i)
            if i + ln > n:
                raise PbfError("length-delimited field overruns message")
            v = buf[i:i + ln]
            i += ln
        elif wt == 1:
            if i + 8 > n:
                raise PbfError("fixed64 overrun")
            v = int.from_bytes(buf[i:i + 8], "little")
            i += 8
        elif wt == 5:
            if i + 4 > n:
                raise PbfError("fixed32 overrun")
            v = int.from_bytes(buf[i:i + 4], "little")
            i += 4
        else:
            raise PbfError(f"unsupported wire type {wt}")
        yield fn, wt, v
    if i != n:
        raise PbfError("message overrun")


def signed64(v):
    return v - (1 << 64) if v >= (1 << 63) else v


def packed_delta_sint64(buf):
    """Zigzag-decode a packed sint64 field and delta-accumulate from 0."""
    out = []
    append = out.append
    i = 0
    n = len(buf)
    acc = 0
    while i < n:
        b = buf[i]
        i += 1
        if b < 0x80:
            v = b
        else:
            v = b & 0x7F
            shift = 7
            while True:
                b = buf[i]
                i += 1
                v |= (b & 0x7F) << shift
                if b < 0x80:
                    break
                shift += 7
        acc += (v >> 1) ^ -(v & 1)
        append(acc)
    return out


# ---------------------------------------------------------------- file walk --

def iter_blobs(data):
    """Yield (type, blob_offset, blob_bytes) for each fileblock."""
    pos = 0
    n = len(data)
    while pos < n:
        if pos + 4 > n:
            raise PbfError("truncated header length")
        hlen = struct.unpack(">I", data[pos:pos + 4])[0]
        pos += 4
        if hlen == 0 or hlen > MAX_HEADER or pos + hlen > n:
            raise PbfError(f"bad BlobHeader length {hlen} at {pos - 4}")
        btype = None
        dsize = None
        for fn, wt, v in iter_fields(data[pos:pos + hlen]):
            if fn == 1 and wt == 2:
                btype = bytes(v).decode("utf-8")
            elif fn == 3 and wt == 0:
                dsize = v
        pos += hlen
        if btype is None or dsize is None:
            raise PbfError("BlobHeader missing type or datasize")
        if dsize > MAX_BLOB or pos + dsize > n:
            raise PbfError(f"bad Blob datasize {dsize}")
        yield btype, pos, data[pos:pos + dsize]
        pos += dsize


def inflate_blob(blob):
    raw_size = None
    payload = None
    kinds = []
    for fn, wt, v in iter_fields(blob):
        if fn == 2 and wt == 0:
            raw_size = v
        elif fn in (1, 3, 4, 5, 6, 7) and wt == 2:
            kinds.append(fn)
            payload = (fn, v)
    if len(kinds) != 1:
        raise PbfError(f"Blob must carry exactly one payload, found fields {kinds}")
    fn, v = payload
    if fn != 3:
        names = {1: "raw", 4: "lzma", 5: "bzip2", 6: "lz4", 7: "zstd"}
        raise PbfError(f"unsupported Blob payload {names.get(fn, fn)}; only zlib_data is handled")
    if raw_size is None or raw_size > MAX_RAW:
        raise PbfError(f"bad raw_size {raw_size}")
    out = zlib.decompress(v)
    if len(out) != raw_size:
        raise PbfError(f"raw_size mismatch {len(out)} != {raw_size}")
    return out


def parse_header_block(buf):
    info = {"required_features": [], "optional_features": [], "writingprogram": None,
            "source": None, "replication_timestamp": None, "replication_seq": None}
    for fn, wt, v in iter_fields(memoryview(buf)):
        if fn == 4 and wt == 2:
            info["required_features"].append(bytes(v).decode("utf-8"))
        elif fn == 5 and wt == 2:
            info["optional_features"].append(bytes(v).decode("utf-8"))
        elif fn == 16 and wt == 2:
            info["writingprogram"] = bytes(v).decode("utf-8")
        elif fn == 17 and wt == 2:
            info["source"] = bytes(v).decode("utf-8")
        elif fn == 32 and wt == 0:
            info["replication_timestamp"] = signed64(v)
        elif fn == 33 and wt == 0:
            info["replication_seq"] = signed64(v)
    extra = set(info["required_features"]) - ALLOWED_REQUIRED
    if extra:
        raise PbfError(f"unsupported required features {sorted(extra)}")
    if "DenseNodes" not in info["required_features"]:
        raise PbfError("file does not declare DenseNodes")
    return info


def parse_dense(buf, info_fields=None):
    """Return (ids, lats, lons, has_denseinfo, has_keys_vals)."""
    seen = {}
    has_info = False
    has_kv = False
    for fn, wt, v in iter_fields(buf):
        if fn in (1, 8, 9):
            if wt != 2:
                raise PbfError(f"DenseNodes field {fn} is not packed")
            if fn in seen:
                raise PbfError(f"DenseNodes field {fn} repeated")
            seen[fn] = v
        elif fn == 5:
            has_info = True
            if info_fields is not None:
                for ifn, _iwt, iv in iter_fields(v):
                    info_fields.add(ifn)
                    # changeset (3) and uid (4) must be anonymized to all-zero deltas
                    if ifn in (3, 4) and any(bytes(iv)):
                        raise PbfError(f"DenseInfo field {ifn} carries non-zero user metadata")
        elif fn == 10:
            has_kv = True
    if 1 not in seen:
        raise PbfError("DenseNodes without id")
    ids = packed_delta_sint64(seen[1])
    lats = packed_delta_sint64(seen.get(8, b""))
    lons = packed_delta_sint64(seen.get(9, b""))
    if not (len(ids) == len(lats) == len(lons)):
        raise PbfError(f"DenseNodes length mismatch id={len(ids)} lat={len(lats)} lon={len(lons)}")
    return ids, lats, lons, has_info, has_kv


def parse_primitive_block(buf, stats):
    """Return list of (ids, lats, lons) per DenseNodes group in block order."""
    gran = 100
    lat_off = 0
    lon_off = 0
    groups = []
    mv = memoryview(buf)
    for fn, wt, v in iter_fields(mv):
        if fn == 2 and wt == 2:
            groups.append(v)
        elif fn == 17 and wt == 0:
            gran = signed64(v)
        elif fn == 19 and wt == 0:
            lat_off = signed64(v)
        elif fn == 20 and wt == 0:
            lon_off = signed64(v)
    if gran != 100 or lat_off != 0 or lon_off != 0:
        raise PbfError(f"unexpected granularity/offsets {gran}/{lat_off}/{lon_off}")
    out = []
    for g in groups:
        kinds = set()
        for fn, wt, v in iter_fields(g):
            if wt != 2:
                raise PbfError(f"PrimitiveGroup field {fn} has wire type {wt}")
            kinds.add(fn)
            if fn == 1:
                stats["plain_nodes"] += 1
            elif fn == 2:
                ids, lats, lons, has_info, has_kv = parse_dense(v, stats.setdefault("_info_fields", set()))
                stats["dense_groups"] += 1
                stats["dense_groups_with_info"] += int(has_info)
                stats["dense_groups_with_keys_vals"] += int(has_kv)
                out.append((ids, lats, lons))
            elif fn == 3:
                stats["ways"] += 1
            elif fn == 4:
                stats["relations"] += 1
            elif fn == 5:
                stats["changesets"] += 1
        if len(kinds) > 1:
            stats["mixed_groups"] += 1
    return out


SNAPSHOT_MIN = 1767225600  # 2026-01-01T00:00:00Z
SNAPSHOT_MAX = 1767312000  # 2026-01-02T00:00:00Z


def check_snapshot(header):
    ts = header.get("replication_timestamp")
    if ts is None or not (SNAPSHOT_MIN <= ts < SNAPSHOT_MAX):
        raise PbfError(f"replication timestamp {ts} is not on 2026-01-01 UTC")


def new_stats():
    return {"blocks": 0, "data_blocks": 0, "dense_groups": 0, "dense_groups_with_info": 0,
            "dense_groups_with_keys_vals": 0, "plain_nodes": 0, "ways": 0, "relations": 0,
            "changesets": 0, "mixed_groups": 0, "nodes": 0, "id_descents": 0}


def decode_file(path):
    """Decode one PBF; return (header_info, lat array('i'), lon array('i'), stats)."""
    data = memoryview(Path(path).read_bytes())
    stats = new_stats()
    header = None
    lat_out = array("i")
    lon_out = array("i")
    last_id = None
    first = True
    for btype, _off, blob in iter_blobs(data):
        stats["blocks"] += 1
        raw = inflate_blob(blob)
        if first:
            if btype != "OSMHeader":
                raise PbfError("first block is not OSMHeader")
            header = parse_header_block(raw)
            first = False
            continue
        if btype != "OSMData":
            raise PbfError(f"unexpected block type {btype}")
        stats["data_blocks"] += 1
        for ids, lats, lons in parse_primitive_block(raw, stats):
            for v in lats:
                if v < -LAT_LIMIT or v > LAT_LIMIT:
                    raise PbfError(f"latitude out of range {v}")
            for v in lons:
                if v < -LON_LIMIT or v > LON_LIMIT:
                    raise PbfError(f"longitude out of range {v}")
            if last_id is not None and ids[0] <= last_id:
                stats["id_descents"] += 1
            prev = ids[0]
            for x in ids[1:]:
                if x <= prev:
                    stats["id_descents"] += 1
                prev = x
            last_id = ids[-1]
            lat_out.extend(lats)
            lon_out.extend(lons)
            stats["nodes"] += len(ids)
    if header is None:
        raise PbfError("empty file")
    check_snapshot(header)
    stats["denseinfo_fields"] = sorted(stats.pop("_info_fields", set()))
    return header, lat_out, lon_out, stats


# ---------------------------------------------------------------- selftest --

def enc_varint(v):
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def enc_key(fn, wt):
    return enc_varint((fn << 3) | wt)


def enc_ld(fn, payload):
    return enc_key(fn, 2) + enc_varint(len(payload)) + payload


def enc_int(fn, v):
    return enc_key(fn, 0) + enc_varint(v & ((1 << 64) - 1) if v < 0 else v)


def zz(v):
    return (v << 1) ^ (v >> 63)


def enc_packed_delta(values):
    out = bytearray()
    prev = 0
    for v in values:
        out += enc_varint(zz(v - prev))
        prev = v
    return bytes(out)


def make_dense(ids, lats, lons, with_info=True):
    msg = enc_ld(1, enc_packed_delta(ids))
    if with_info:
        info = enc_ld(1, b"".join(enc_varint(1) for _ in ids))
        msg += enc_ld(5, info)
    msg += enc_ld(8, enc_packed_delta(lats)) + enc_ld(9, enc_packed_delta(lons))
    msg += enc_ld(10, b"\x00" * len(ids))
    return msg


def make_fileblock(btype, raw, compress=True):
    if compress:
        blob = enc_int(2, len(raw)) + enc_ld(3, zlib.compress(raw))
    else:
        blob = enc_ld(1, raw) + enc_int(2, len(raw))
    hdr = enc_ld(1, btype.encode()) + enc_int(3, len(blob))
    return struct.pack(">I", len(hdr)) + hdr + blob


def build_synthetic(groups_per_block, seed=7):
    import random
    rng = random.Random(seed)
    header = (enc_ld(4, b"OsmSchema-V0.6") + enc_ld(4, b"DenseNodes") + enc_ld(16, b"selftest")
              + enc_int(32, 1767302490))
    out = make_fileblock("OSMHeader", header)
    nid = 1000
    exp_lat, exp_lon = [], []
    for block_groups in groups_per_block:
        block = enc_ld(1, enc_ld(1, b"") + enc_ld(1, b"k"))
        for kind, n in block_groups:
            if kind == "dense":
                ids, lats, lons = [], [], []
                lat = rng.randint(-LAT_LIMIT, LAT_LIMIT)
                lon = rng.randint(-LON_LIMIT, LON_LIMIT)
                for _ in range(n):
                    nid += rng.randint(1, 5000)
                    lat = max(-LAT_LIMIT, min(LAT_LIMIT, lat + rng.randint(-10**7, 10**7)))
                    lon = max(-LON_LIMIT, min(LON_LIMIT, lon + rng.randint(-10**7, 10**7)))
                    ids.append(nid)
                    lats.append(lat)
                    lons.append(lon)
                exp_lat += lats
                exp_lon += lons
                block += enc_ld(2, enc_ld(2, make_dense(ids, lats, lons)))
            elif kind == "way":
                block += enc_ld(2, enc_ld(3, enc_int(1, 5) + enc_ld(8, enc_varint(2))))
        block += enc_int(17, 100)
        out += make_fileblock("OSMData", block)
    return out, exp_lat, exp_lon


def selftest(tmpdir):
    tmp = Path(tmpdir)
    tmp.mkdir(parents=True, exist_ok=True)
    # varint and zigzag edge cases
    for v in (0, 1, -1, 2**31 - 1, -2**31, 2**40 + 3, -(2**62)):
        enc = enc_varint(zz(v))
        assert packed_delta_sint64(enc) == [v], v
    assert packed_delta_sint64(enc_packed_delta([5, 3, 10, -7])) == [5, 3, 10, -7]
    # explicit extreme coordinates
    blob, el, eo = build_synthetic([[("dense", 3)]])
    # multi-group, multi-block with ways interleaved
    layout = [[("dense", 1)], [("dense", 500), ("dense", 1), ("dense", 777)],
              [("dense", 8000)], [("way", 0)], [("dense", 2), ("way", 0)]]
    data, exp_lat, exp_lon = build_synthetic(layout)
    p = tmp / "synthetic.osm.pbf"
    p.write_bytes(data)
    header, lat, lon, stats = decode_file(p)
    assert list(lat) == exp_lat and list(lon) == exp_lon, "round-trip mismatch"
    assert stats["dense_groups"] == 6 and stats["ways"] == 2 and stats["plain_nodes"] == 0
    assert stats["id_descents"] == 0 and stats["nodes"] == len(exp_lat)
    assert stats["denseinfo_fields"] == [1], stats["denseinfo_fields"]
    assert header["writingprogram"] == "selftest"
    # extreme values
    ids = [1, 2, 3, 4]
    lats = [LAT_LIMIT, -LAT_LIMIT, 0, LAT_LIMIT]
    lons = [-LON_LIMIT, LON_LIMIT, -LON_LIMIT, 1]
    hdr = enc_ld(4, b"OsmSchema-V0.6") + enc_ld(4, b"DenseNodes") + enc_int(32, 1767302490)
    blk = enc_ld(2, enc_ld(2, make_dense(ids, lats, lons, with_info=False)))
    p2 = tmp / "extreme.osm.pbf"
    p2.write_bytes(make_fileblock("OSMHeader", hdr) + make_fileblock("OSMData", blk))
    _, lat2, lon2, _ = decode_file(p2)
    assert list(lat2) == lats and list(lon2) == lons
    # rejections: raw blob, granularity, out of range
    p3 = tmp / "raw.osm.pbf"
    p3.write_bytes(make_fileblock("OSMHeader", hdr, compress=False))
    try:
        decode_file(p3)
        raise AssertionError("raw blob accepted")
    except PbfError:
        pass
    p4 = tmp / "gran.osm.pbf"
    p4.write_bytes(make_fileblock("OSMHeader", hdr) + make_fileblock("OSMData", blk + enc_int(17, 1000)))
    try:
        decode_file(p4)
        raise AssertionError("granularity 1000 accepted")
    except PbfError:
        pass
    p5 = tmp / "range.osm.pbf"
    bad = enc_ld(2, enc_ld(2, make_dense([1], [LAT_LIMIT + 1], [0], with_info=False)))
    p5.write_bytes(make_fileblock("OSMHeader", hdr) + make_fileblock("OSMData", bad))
    try:
        decode_file(p5)
        raise AssertionError("out-of-range latitude accepted")
    except PbfError:
        pass
    p6 = tmp / "plain.osm.pbf"
    plain = enc_ld(2, enc_ld(1, enc_int(1, zz(5)) + enc_int(8, zz(1)) + enc_int(9, zz(2))))
    p6.write_bytes(make_fileblock("OSMHeader", hdr) + make_fileblock("OSMData", plain))
    _, l6, _, s6 = decode_file(p6)
    assert len(l6) == 0 and s6["plain_nodes"] == 1
    p7 = tmp / "stale.osm.pbf"
    stale = enc_ld(4, b"OsmSchema-V0.6") + enc_ld(4, b"DenseNodes") + enc_int(32, 1767312000)
    p7.write_bytes(make_fileblock("OSMHeader", stale) + make_fileblock("OSMData", blk))
    try:
        decode_file(p7)
        raise AssertionError("non-2026-01-01 snapshot accepted")
    except PbfError:
        pass
    p8 = tmp / "uid.osm.pbf"
    dn = (enc_ld(1, enc_packed_delta([1, 2])) + enc_ld(5, enc_ld(4, enc_packed_delta([0, 42])))
          + enc_ld(8, enc_packed_delta([1, 2])) + enc_ld(9, enc_packed_delta([3, 4])))
    p8.write_bytes(make_fileblock("OSMHeader", hdr) + make_fileblock("OSMData", enc_ld(2, enc_ld(2, dn))))
    try:
        decode_file(p8)
        raise AssertionError("non-zero uid accepted")
    except PbfError:
        pass
    print(f"selftest ok: {len(exp_lat)} synthetic nodes in {stats['dense_groups']} groups")
    return p


# ---------------------------------------------------------------- commands --

def read_plan(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    return rows


def inspect_cmd(paths):
    for p in paths:
        data = memoryview(Path(p).read_bytes())
        n = 0
        header = None
        first_dense = None
        for btype, _off, blob in iter_blobs(data):
            if n == 0:
                if btype != "OSMHeader":
                    raise PbfError(f"{p}: first block {btype}")
                header = parse_header_block(inflate_blob(blob))
            elif btype != "OSMData":
                raise PbfError(f"{p}: block type {btype}")
            elif first_dense is None:
                st = new_stats()
                groups = parse_primitive_block(inflate_blob(blob), st)
                if groups:
                    first_dense = (len(groups[0][0]), groups[0][1][0], groups[0][2][0])
            n += 1
        if first_dense is None:
            raise PbfError(f"{p}: no DenseNodes in first data blocks")
        check_snapshot(header)
        ts = header["replication_timestamp"]
        print(json.dumps({"file": Path(p).name, "fileblocks": n, "replication_timestamp": ts,
                          "writingprogram": header["writingprogram"],
                          "required": header["required_features"],
                          "optional": header["optional_features"],
                          "first_group_nodes": first_dense[0]}))


def build_one(args):
    path, region = args
    header, lat, lon, stats = decode_file(path)
    if sys.byteorder != "little":
        lat.byteswap()
        lon.byteswap()
    return region, header, lat.tobytes(), lon.tobytes(), stats


def build_cmd(a):
    plan = read_plan(a.plan)
    samples = Path(a.samples_dir)
    data_root = Path(a.data_root)
    index_path = Path(a.index)
    stats_path = Path(a.stats)
    for d in (samples / LAT_SERIES, samples / LON_SERIES, index_path.parent, stats_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    for sd in (samples / LAT_SERIES, samples / LON_SERIES):
        for old in sd.glob("*.bin"):
            old.unlink()
    jobs = [(str(Path(a.download_dir) / r["file"]), r["region"]) for r in plan]
    rows = []
    per_file = {}
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for region, header, lat_b, lon_b, st in ex.map(build_one, jobs):
            if st["plain_nodes"] or st["changesets"]:
                raise PbfError(f"{region}: unexpected plain nodes/changesets {st}")
            if st["id_descents"]:
                raise PbfError(f"{region}: node ids not strictly ascending ({st['id_descents']})")
            n = st["nodes"]
            if n < 1000:
                raise PbfError(f"{region}: only {n} nodes")
            entry = {"stats": st, "header": header, "samples": {}}
            for series, blob in ((LAT_SERIES, lat_b), (LON_SERIES, lon_b)):
                arr = array("i")
                arr.frombytes(blob)
                if sys.byteorder != "little":
                    arr.byteswap()
                lo, hi = min(arr), max(arr)
                if lo == hi:
                    raise PbfError(f"{region} {series}: constant stream")
                out = samples / series / f"{region}.bin"
                out.write_bytes(blob)
                sha = hashlib.sha256(blob).hexdigest()
                rows.append({"dataset_id": DATASET_ID, "series_id": series,
                             "sample_path": str(out.relative_to(data_root)),
                             "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                             "element_size_bytes": 4, "sample_size_bytes": len(blob),
                             "value_count": n, "min": lo, "max": hi, "sha256": sha,
                             "source_extract": region})
                entry["samples"][series] = {"values": n, "min": lo, "max": hi, "sha256": sha}
            per_file[region] = entry
            print(f"{region}: nodes={n} groups={st['dense_groups']} ways={st['ways']} "
                  f"relations={st['relations']} lat=[{entry['samples'][LAT_SERIES]['min']},"
                  f"{entry['samples'][LAT_SERIES]['max']}] lon=[{entry['samples'][LON_SERIES]['min']},"
                  f"{entry['samples'][LON_SERIES]['max']}]", flush=True)
    rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    totals = {}
    for r in rows:
        t = totals.setdefault(r["series_id"], {"samples": 0, "values": 0, "bytes": 0})
        t["samples"] += 1
        t["values"] += r["value_count"]
        t["bytes"] += r["sample_size_bytes"]
    stats_path.write_text(json.dumps({"totals": totals, "extracts": per_file}, indent=1, sort_keys=True))
    print(json.dumps(totals, sort_keys=True))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("selftest")
    s.add_argument("--tmpdir", default="/tmp/autocollect/geofabrik_osm_densenode_latlon_e7_i32/selftest")
    i = sub.add_parser("inspect")
    i.add_argument("paths", nargs="+")
    b = sub.add_parser("build")
    b.add_argument("--plan", required=True)
    b.add_argument("--download-dir", required=True)
    b.add_argument("--samples-dir", required=True)
    b.add_argument("--data-root", required=True)
    b.add_argument("--index", required=True)
    b.add_argument("--stats", required=True)
    b.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest(a.tmpdir)
    elif a.cmd == "inspect":
        inspect_cmd(a.paths)
    else:
        build_cmd(a)


if __name__ == "__main__":
    try:
        main()
    except PbfError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
