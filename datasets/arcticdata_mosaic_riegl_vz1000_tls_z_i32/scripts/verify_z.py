#!/usr/bin/env python3
"""Independent verification of the MOSAiC TLS native int32 Z-code samples.

Does not import mosaic_tls_z.py. Re-parses every downloaded prefix with its
own header/VLR reader, re-extracts Z with struct.iter_unpack over the full
34-byte PDRF-1 + extra-bytes record layout, and compares with the sample files,
the index and the manifest totals. Same missing-value policy as build (LAS Z
has no no-data value; every record is kept verbatim) and the same degeneracy
checks (constant, < 1000 distinct values, one value > 20%). Also checks that
every Z code lies inside the header Z bounds, that most samples need more than
16 bits, and that no source URL is a source of the reflectance recipe.
"""
import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "arcticdata_mosaic_riegl_vz1000_tls_z_i32"
SERIES_ID = "mosaic_tls_z_i32"
N = 1_000_000
OFFSET = 1060
REC = struct.Struct("<iiiHBBbBHdhhh")  # PDRF 1 core + Amplitude, Reflectance, Deviation
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def read_tsv(path):
    with open(path, encoding="utf-8") as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(cols, line.rstrip("\n").split("\t"))) for line in fh if line.strip()]


def header_info(buf):
    if buf[0:4] != b"LASF" or buf[24:26] != b"\x01\x04":
        fail("not a LAS 1.4 file")
    hsize, offset, nvlr, pdrf, reclen = struct.unpack_from("<HIIBH", buf, 94)
    sx, sy, sz, ox, oy, oz = struct.unpack_from("<6d", buf, 131)
    zmax_m, zmin_m = struct.unpack_from("<2d", buf, 211)
    npts = struct.unpack_from("<Q", buf, 247)[0]
    if (pdrf, reclen, offset) != (1, 34, OFFSET):
        fail(f"layout pdrf={pdrf} reclen={reclen} offset={offset}")
    if (sx, sy, sz) != (0.00025, 0.00025, 0.00025):
        fail(f"scale {(sx, sy, sz)}")
    p, eb = hsize, None
    for _ in range(nvlr):
        user = buf[p + 2:p + 18].split(b"\0")[0]
        rid, rlen = struct.unpack_from("<HH", buf, p + 18)
        if user == b"LASF_Spec" and rid == 4:
            eb = [buf[q + 4:q + 36].split(b"\0")[0].decode() for q in range(p + 54, p + 54 + rlen, 192)]
        p += 54 + rlen
    if p > offset:
        fail("VLRs overrun point data")
    if eb != ["Amplitude", "Reflectance", "Deviation"]:
        fail(f"extra bytes {eb}")
    lo = round((zmin_m - oz) / sz) - 2
    hi = round((zmax_m - oz) / sz) + 2
    return npts, oz, lo, hi


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--exclude-sources", default="")
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()

    with open(args.manifest, "rb") as fh:
        man = tomllib.load(fh)
    if man["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    if len(man["series"]) != 1 or man["series"][0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    ser = man["series"][0]
    for k, v in (("role", "primary"), ("numeric_kind", "int"), ("bit_width", 32), ("endianness", "little")):
        if ser.get(k) != v:
            fail(f"manifest series {k}={ser.get(k)!r}")

    sources = read_tsv(args.sources)
    if args.exclude_sources and os.path.exists(args.exclude_sources):
        refl = {r["url"] for r in read_tsv(args.exclude_sources)}
        both = refl & {s["url"] for s in sources}
        if both:
            fail(f"{len(both)} source file(s) reused from the reflectance recipe")
        print(f"disjoint from reflectance recipe ({len(refl)} files there)")
    projects = [(s["site"], s["project"]) for s in sources]
    if len(set(projects)) != len(projects) or len({s["scan_ts"] for s in sources}) != len(sources):
        fail("more than one scan per project or repeated scan timestamp")

    idx_path = os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    if len(index) != len(sources):
        fail(f"index has {len(index)} rows, sources {len(sources)}")
    sample_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    listed = sorted(os.path.basename(r["sample_path"]) for r in index)
    if on_disk != listed:
        fail(f"sample directory and index disagree ({len(on_disk)} files vs {len(listed)} rows)")

    total_v = total_b = wide = 0
    sizes = []
    for src, row in zip(sources, index):
        missing = INDEX_KEYS - row.keys()
        if missing:
            fail(f"index row missing {missing}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            fail(f"index row fields {row['sample_path']}")
        if row["source_url"] != src["url"] or row["scan_ts"] != src["scan_ts"]:
            fail(f"index/source order mismatch at {src['local_name']}")
        las = os.path.join(args.data_root, "downloads", DATASET_ID, "las", src["local_name"])
        with open(las, "rb") as fh:
            buf = fh.read()
        if int(src["prefix_points"]) != N or len(buf) != OFFSET + N * 34:
            fail(f"{las}: size {len(buf)}")
        if hashlib.sha256(buf[:OFFSET]).hexdigest() != src["header_sha256"]:
            fail(f"{las}: header digest")
        if src["prefix_sha256"] and hashlib.sha256(buf).hexdigest() != src["prefix_sha256"]:
            fail(f"{las}: prefix digest")
        npts, oz, lo, hi = header_info(buf)
        if npts != int(src["point_count"]) or npts < N:
            fail(f"{las}: point count")
        if float(src["z_offset"]) != oz or row["z_offset"] != oz or row["z_scale"] != 0.00025:
            fail(f"{las}: Z offset/scale provenance differs")
        expect = [r[2] for r in REC.iter_unpack(memoryview(buf)[OFFSET:])]
        path = os.path.join(args.data_root, row["sample_path"])
        with open(path, "rb") as fh:
            raw = fh.read()
        if len(raw) != 4 * N or row["value_count"] != N or row["sample_size_bytes"] != len(raw):
            fail(f"{path}: size/count")
        got = list(struct.unpack(f"<{N}i", raw))
        if got != expect:
            bad = next(i for i, (a, b) in enumerate(zip(got, expect)) if a != b)
            fail(f"{path}: value mismatch at {bad}: {got[bad]} != {expect[bad]}")
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            fail(f"{path}: sha256 differs from index")
        cnt = collections.Counter(got)
        mn, mx = min(got), max(got)
        top = cnt.most_common(1)[0][1] / N
        if (mn, mx, len(cnt)) != (row["min"], row["max"], row["distinct_values"]):
            fail(f"{path}: stats differ from index")
        if mn == mx or len(cnt) < 1000 or top > 0.20:
            fail(f"{path}: degenerate (distinct={len(cnt)} top={top:.4f})")
        if mn < lo or mx > hi:
            fail(f"{path}: Z codes {mn}..{mx} outside header bounds {lo}..{hi}")
        beyond16 = mn < -32768 or mx > 32767
        wide += beyond16
        total_v += N
        total_b += len(raw)
        sizes.append(N)
        print(f"ok {os.path.basename(path)} min={mn} max={mx} span={mx - mn} distinct={len(cnt)} "
              f"top={top:.5f} beyond_int16={beyond16}")

    if len({r["sha256"] for r in index}) != len(index):
        fail("duplicate samples")
    if wide * 2 <= len(index):
        fail(f"only {wide}/{len(index)} samples need more than 16 bits")
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total_b:
        fail(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(index)}/{total_b}")
    sizes.sort()
    if total_v < 10_000 or sizes[len(sizes) // 2] < 1_000:
        fail("below acceptance floor")
    print(f"verify=ok samples={len(index)} values={total_v} bytes={total_b} beyond_int16={wide}/{len(index)}")


if __name__ == "__main__":
    main()
