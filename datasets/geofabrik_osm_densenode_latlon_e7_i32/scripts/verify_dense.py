#!/usr/bin/env python3
"""Independent verifier for geofabrik_osm_densenode_latlon_e7_i32.

Deliberately does not import osm_pbf_dense.py: it re-implements the PBF walk
with a different code path (struct-free varint reader over bytes, explicit
granularity/offset formula lat_e7 = (lat_offset + granularity * raw) / 100)
and compares the re-derived streams byte-for-byte with the emitted samples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
import zlib
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "geofabrik_osm_densenode_latlon_e7_i32"
SERIES = ("osm_densenode_lat_e7_i32", "osm_densenode_lon_e7_i32")
LIMITS = {"osm_densenode_lat_e7_i32": 900_000_000, "osm_densenode_lon_e7_i32": 1_800_000_000}
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def varint(b, i):
    shift = 0
    out = 0
    while True:
        c = b[i]
        i += 1
        out |= (c & 127) << shift
        if not c & 128:
            return out, i
        shift += 7


def fields(b):
    i, n = 0, len(b)
    while i < n:
        k, i = varint(b, i)
        wt = k & 7
        if wt == 0:
            v, i = varint(b, i)
        elif wt == 2:
            ln, i = varint(b, i)
            v = b[i:i + ln]
            i += ln
        elif wt == 1:
            v = b[i:i + 8]
            i += 8
        elif wt == 5:
            v = b[i:i + 4]
            i += 4
        else:
            raise ValueError(f"wire type {wt}")
        yield k >> 3, wt, v


def unzigzag_cumsum(b):
    vals = []
    total = 0
    i, n = 0, len(b)
    while i < n:
        u, i = varint(b, i)
        total += -(u >> 1) - 1 if u & 1 else u >> 1
        vals.append(total)
    return vals


def as_signed(v):
    return v - (1 << 64) if v >> 63 else v


def rederive(path):
    data = Path(path).read_bytes()
    lat = array("i")
    lon = array("i")
    pos = 0
    nblocks = 0
    while pos < len(data):
        hlen = int.from_bytes(data[pos:pos + 4], "big")
        pos += 4
        hdr = dict((f, v) for f, _w, v in fields(data[pos:pos + hlen]))
        pos += hlen
        btype = bytes(hdr[1]).decode()
        size = hdr[3]
        blob = dict((f, v) for f, _w, v in fields(data[pos:pos + size]))
        pos += size
        if 3 not in blob:
            raise ValueError("non-zlib blob")
        raw = zlib.decompress(blob[3])
        if len(raw) != blob[2]:
            raise ValueError("raw_size mismatch")
        nblocks += 1
        if btype != "OSMData":
            continue
        gran, lat_off, lon_off = 100, 0, 0
        groups = []
        for f, _w, v in fields(raw):
            if f == 2:
                groups.append(v)
            elif f == 17:
                gran = as_signed(v)
            elif f == 19:
                lat_off = as_signed(v)
            elif f == 20:
                lon_off = as_signed(v)
        for g in groups:
            for f, _w, v in fields(g):
                if f == 1:
                    raise ValueError("plain Node present")
                if f != 2:
                    continue
                d = {}
                for df, _dw, dv in fields(v):
                    if df in (8, 9):
                        d[df] = dv
                la = unzigzag_cumsum(d.get(8, b""))
                lo = unzigzag_cumsum(d.get(9, b""))
                if len(la) != len(lo):
                    raise ValueError("lat/lon length mismatch")
                for x in la:
                    num = lat_off + gran * x
                    if num % 100:
                        raise ValueError("latitude not on the 1e-7 lattice")
                    lat.append(num // 100)
                for x in lo:
                    num = lon_off + gran * x
                    if num % 100:
                        raise ValueError("longitude not on the 1e-7 lattice")
                    lon.append(num // 100)
    if sys.byteorder != "little":
        lat.byteswap()
        lon.byteswap()
    return Path(path).name, lat.tobytes(), lon.tobytes(), nblocks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    root = Path(a.data_root)

    with open(a.sources, encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(head, ln.rstrip("\n").split("\t"))) for ln in fh if ln.strip()]
    regions = {s["region"]: s for s in sources}
    if len(regions) != len(sources):
        fail("duplicate region in sources.tsv")

    rows = [json.loads(ln) for ln in open(a.index, encoding="utf-8") if ln.strip()]
    by_key = {}
    for r in rows:
        missing = INDEX_KEYS - set(r)
        if missing:
            fail(f"index row missing {sorted(missing)}")
        if r["dataset_id"] != DATASET_ID or r["series_id"] not in SERIES:
            fail(f"bad ids in {r}")
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != ("int", 32, "little", 4):
            fail(f"bad dtype fields in {r}")
        if r["sample_size_bytes"] != 4 * r["value_count"]:
            fail(f"size/count mismatch in {r}")
        region = Path(r["sample_path"]).stem
        if region not in regions:
            fail(f"sample for unknown region {region}")
        key = (r["series_id"], region)
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r
    for s in SERIES:
        for region in regions:
            if (s, region) not in by_key:
                fail(f"missing sample {s}/{region}")
    on_disk = {(p.parent.name, p.stem) for s in SERIES for p in (root / "samples" / DATASET_ID / s).glob("*.bin")}
    if on_disk != set(by_key):
        fail(f"sample files and index disagree: {sorted(on_disk ^ set(by_key))[:5]}")

    jobs = [str(Path(a.download_dir) / regions[r]["file"]) for r in sorted(regions)]
    name_to_region = {regions[r]["file"]: r for r in regions}
    seen_hashes = {}
    totals = {s: [0, 0, 0] for s in SERIES}
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for fname, lat_b, lon_b, nblocks in ex.map(rederive, jobs):
            region = name_to_region[fname]
            for s, blob in zip(SERIES, (lat_b, lon_b)):
                r = by_key[(s, region)]
                sample = (root / r["sample_path"]).read_bytes()
                if sample != blob:
                    fail(f"{s}/{region}: re-derived stream differs from emitted sample")
                if len(sample) != r["sample_size_bytes"]:
                    fail(f"{s}/{region}: size mismatch")
                h = hashlib.sha256(sample).hexdigest()
                if r.get("sha256") and r["sha256"] != h:
                    fail(f"{s}/{region}: sha256 mismatch with index")
                if h in seen_hashes:
                    fail(f"{s}/{region}: duplicate of {seen_hashes[h]}")
                seen_hashes[h] = f"{s}/{region}"
                arr = array("i")
                arr.frombytes(sample)
                if sys.byteorder != "little":
                    arr.byteswap()
                lo, hi = min(arr), max(arr)
                lim = LIMITS[s]
                if lo < -lim or hi > lim:
                    fail(f"{s}/{region}: value out of range [{lo},{hi}]")
                if lo == hi:
                    fail(f"{s}/{region}: constant")
                if ("min" in r and r["min"] != lo) or ("max" in r and r["max"] != hi):
                    fail(f"{s}/{region}: index min/max mismatch")
                distinct = len(set(arr))
                if distinct < 0.05 * len(arr):
                    fail(f"{s}/{region}: degenerate, only {distinct} distinct of {len(arr)}")
                diffs = sum(1 for i in range(1, len(arr)) if arr[i] != arr[i - 1])
                if diffs < 0.5 * (len(arr) - 1):
                    fail(f"{s}/{region}: degenerate, only {diffs} changes")
                if len(arr) < 1000:
                    fail(f"{s}/{region}: below 1000 values")
                t = totals[s]
                t[0] += 1
                t[1] += len(arr)
                t[2] += len(sample)
            print(f"ok {region}: {len(lat_b) // 4} nodes, {nblocks} fileblocks", flush=True)

    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    mseries = {s["id"]: s for s in manifest["series"]}
    for s in SERIES:
        n, vals, size = totals[s]
        if s not in mseries:
            fail(f"manifest lacks series {s}")
        m = mseries[s]
        if m["sample_count"] != n or m["total_size_bytes"] != size:
            fail(f"manifest totals for {s} ({m['sample_count']}, {m['total_size_bytes']}) != realized ({n}, {size})")
        print(f"{s}: samples={n} values={vals} bytes={size}")
    if sum(t[2] for t in totals.values()) > 1_000_000_000:
        fail("primary output exceeds 1,000,000,000 bytes")
    print("verify ok")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, IndexError, zlib.error) as e:
        fail(f"{type(e).__name__}: {e}")
