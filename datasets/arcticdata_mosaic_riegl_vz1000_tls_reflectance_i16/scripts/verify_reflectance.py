#!/usr/bin/env python3
"""Independent verification of the MOSAiC TLS Reflectance int16 samples.

Does not import mosaic_tls.py. Re-parses every downloaded prefix with its own
header/VLR reader, re-extracts Reflectance with struct.iter_unpack over the
full 34-byte PDRF-1 + extra-bytes record layout, and compares with the sample
files, the index and the manifest totals. Applies the same missing-value
policy (no-data -32768 kept verbatim, at most 5% per sample) and degeneracy
checks as build.
"""
import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16"
SERIES_ID = "mosaic_tls_reflectance_i16"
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
    npts = struct.unpack_from("<Q", buf, 247)[0]
    if (pdrf, reclen, offset) != (1, 34, 1060):
        fail(f"layout pdrf={pdrf} reclen={reclen} offset={offset}")
    p, eb = hsize, None
    for _ in range(nvlr):
        user = buf[p + 2:p + 18].split(b"\0")[0]
        rid, rlen = struct.unpack_from("<HH", buf, p + 18)
        if user == b"LASF_Spec" and rid == 4:
            eb = [(buf[q + 4:q + 36].split(b"\0")[0].decode(), buf[q + 2], buf[q + 3],
                   struct.unpack_from("<d", buf, q + 112)[0])
                  for q in range(p + 54, p + 54 + rlen, 192)]
        p += 54 + rlen
    if p > offset:
        fail("VLRs overrun point data")
    if eb is None or [e[0] for e in eb] != ["Amplitude", "Reflectance", "Deviation"]:
        fail(f"extra bytes {eb}")
    if any(e[1] != 4 for e in eb) or eb[1][3] != 0.01 or not eb[1][2] & 8:
        fail(f"extra-bytes types/scale {eb}")
    return npts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()

    with open(args.manifest, "rb") as fh:
        man = tomllib.load(fh)
    if man["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(man["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ser = series[0]
    for k, v in (("role", "primary"), ("numeric_kind", "int"), ("bit_width", 16), ("endianness", "little")):
        if ser.get(k) != v:
            fail(f"manifest series {k}={ser.get(k)!r}")

    sources = read_tsv(args.sources)
    idx_path = os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    if len(index) != len(sources):
        fail(f"index has {len(index)} rows, sources {len(sources)}")
    sample_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir))
    listed = sorted(os.path.basename(r["sample_path"]) for r in index)
    if on_disk != listed:
        fail(f"sample directory and index disagree ({len(on_disk)} files vs {len(listed)} rows)")

    total_v = total_b = 0
    sizes = []
    global_min, global_max = 32767, -32768
    for src, row in zip(sources, index):
        missing = INDEX_KEYS - row.keys()
        if missing:
            fail(f"index row missing {missing}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            fail(f"index row fields {row['sample_path']}")
        if row["source_url"] != src["url"] or row["scan_ts"] != src["scan_ts"]:
            fail(f"index/source order mismatch at {src['local_name']}")
        las = os.path.join(args.data_root, "downloads", DATASET_ID, "las", src["local_name"])
        with open(las, "rb") as fh:
            buf = fh.read()
        n = int(src["prefix_points"])
        if len(buf) != 1060 + n * 34:
            fail(f"{las}: size {len(buf)}")
        if hashlib.sha256(buf[:1060]).hexdigest() != src["header_sha256"]:
            fail(f"{las}: header digest")
        if src["prefix_sha256"] and hashlib.sha256(buf).hexdigest() != src["prefix_sha256"]:
            fail(f"{las}: prefix digest")
        npts = header_info(buf)
        if npts != int(src["point_count"]) or n != min(1_500_000, npts):
            fail(f"{las}: point count")
        expect = [r[11] for r in REC.iter_unpack(memoryview(buf)[1060:])]
        path = os.path.join(args.data_root, row["sample_path"])
        with open(path, "rb") as fh:
            raw = fh.read()
        if len(raw) != 2 * n or row["value_count"] != n or row["sample_size_bytes"] != len(raw):
            fail(f"{path}: size/count")
        got = list(struct.unpack(f"<{n}h", raw))
        if got != expect:
            bad = next(i for i, (a, b) in enumerate(zip(got, expect)) if a != b)
            fail(f"{path}: value mismatch at {bad}: {got[bad]} != {expect[bad]}")
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            fail(f"{path}: sha256 differs from index")
        cnt = collections.Counter(got)
        mn, mx = min(got), max(got)
        nod = cnt.get(-32768, 0)
        top = cnt.most_common(1)[0][1] / n
        if (mn, mx, len(cnt), nod) != (row["min"], row["max"], row["distinct_values"], row["nodata_count"]):
            fail(f"{path}: stats differ from index")
        if mn == mx or len(cnt) < 200 or top > 0.20 or nod > 0.05 * n:
            fail(f"{path}: degenerate (distinct={len(cnt)} top={top:.3f} nodata={nod})")
        global_min, global_max = min(global_min, mn), max(global_max, mx)
        total_v += n
        total_b += len(raw)
        sizes.append(n)
        print(f"ok {os.path.basename(path)} n={n} min={mn} max={mx} distinct={len(cnt)} nodata={nod} top={top:.4f}")

    if len({r['sha256'] for r in index}) != len(index):
        fail("duplicate samples")
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total_b:
        fail(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(index)}/{total_b}")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total_v < 10_000 or median < 1_000:
        fail("below acceptance floor")
    print(f"verify=ok samples={len(index)} values={total_v} bytes={total_b} median={median} "
          f"range={global_min}..{global_max}")


if __name__ == "__main__":
    main()
