#!/usr/bin/env python3
"""Independently re-derive and check the read-length samples.

usage: verify_lengths.py DATA_ROOT RECIPE_DIR

It inflates each pinned summary with a raw zlib stream decoder that handles
multi-member gzip, splits bytes on TAB, locates sequence_length_template by
header name, and applies the same policy as the build: drop and count zeros,
and treat bad rows or values >= 2**32 as fatal. The re-derived '<I' bytes
must equal each sample file byte for byte. It also checks the index fields,
min/max computed from the stored uint32 values, the floors, the claimed
scope (22 flowcells, 22 individuals), the manifest totals, the stats
sidecar cross-checks, and rejects constant or degenerate series.
"""
import csv
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "hprc_ont_r1041_ul_dorado_read_length_u32"
SERIES_ID = "ont_ul_read_length_u32"
EXPECTED_FILES = 22
HEADER = (b"filename\tread_id\trun_id\tchannel\tmux\tstart_time\tduration\ttemplate_start\t"
          b"template_duration\tsequence_length_template\tmean_qscore_template\tbarcode")


def gz_lines(path):
    """Yield lines (bytes, without newline) of a possibly multi-member gzip file."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    fed = False  # whether the current member decoder has received input
    members = 0
    tail = b""
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 22)
            if not chunk:
                break
            while chunk:
                fed = True
                out = d.decompress(chunk)
                if out:
                    buf = tail + out
                    lines = buf.split(b"\n")
                    tail = lines.pop()
                    yield from lines
                if d.eof:  # member complete; zlib has checked CRC32 and ISIZE
                    members += 1
                    chunk = d.unused_data
                    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    fed = False
                else:
                    chunk = b""
    if fed or members == 0:
        raise SystemExit(f"VERIFY FAIL: {path}: truncated gzip stream")
    if tail:
        yield tail


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    ddir = os.path.join(data_root, "downloads", DATASET_ID)
    pins = list(csv.DictReader(open(os.path.join(recipe_dir, "scripts", "summaries.tsv"), encoding="utf-8"), delimiter="\t"))
    if len(pins) != EXPECTED_FILES:
        fail(f"{len(pins)} pinned summaries, expected {EXPECTED_FILES}")
    index = [json.loads(l) for l in open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8")]
    if len(index) != EXPECTED_FILES:
        fail(f"index has {len(index)} rows, expected {EXPECTED_FILES}")
    by_path = {row["sample_path"]: row for row in index}
    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest does not declare the series exactly once")
    individuals = set()
    total_bytes = 0
    counts = []
    for p in pins:
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{p['ordinal']}_{p['individual']}.bin"
        row = by_path.get(rel)
        if row is None:
            fail(f"index lacks {rel}")
        src = os.path.join(ddir, f"{p['ordinal']}_{p['individual']}_summary.txt.gz")
        if os.path.getsize(src) != int(p["size_bytes"]):
            fail(f"{src}: size differs from pin")
        it = gz_lines(src)
        header = next(it)
        if header != HEADER:
            fail(f"{src}: header mismatch")
        col = header.split(b"\t").index(b"sequence_length_template")
        h = hashlib.sha256()
        packed = bytearray()
        n = zeros = rows = 0
        vmin, vmax = 1 << 32, -1
        above = 0
        distinct = set()
        for line in it:
            if not line:
                fail(f"{src}: empty line inside table")
            parts = line.split(b"\t")
            if len(parts) != 12:
                fail(f"{src}: row with {len(parts)} fields")
            rows += 1
            if not parts[col].isdigit():
                fail(f"{src}: non-integer length {parts[col]!r}")
            v = int(parts[col])
            if v >= 1 << 32:
                fail(f"{src}: invalid length {parts[col]!r}")
            if v == 0:
                zeros += 1
                continue
            packed += struct.pack("<I", v)
            if len(packed) >= 1 << 22:
                h.update(packed)
                packed.clear()
            n += 1
            vmin = min(vmin, v)
            vmax = max(vmax, v)
            if v > 65535:
                above += 1
            if len(distinct) < 5000:
                distinct.add(v)
        h.update(packed)
        sample = os.path.join(data_root, rel)
        size = os.path.getsize(sample)
        fh = hashlib.sha256()
        with open(sample, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 22), b""):
                fh.update(chunk)
        # Stored-dtype stats straight from the sample file.
        with open(sample, "rb") as f:
            buf = f.read()
        stored = struct.unpack(f"<{len(buf) // 4}I", buf)
        if size != 4 * n or fh.hexdigest() != h.hexdigest():
            fail(f"{rel}: bytes differ from re-derivation (size {size}, expected {4 * n})")
        if min(stored) != vmin or max(stored) != vmax or 0 in stored:
            fail(f"{rel}: stored min/max/zero mismatch")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
                  "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": size, "value_count": n,
                  "min": vmin, "max": vmax, "sha256": h.hexdigest(), "individual": p["individual"],
                  "source_rows": rows, "zero_length_dropped": zeros}
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{rel}: index {k}={row.get(k)!r}, expected {v!r}")
        if n < 1000:
            fail(f"{rel}: {n} values < 1000")
        if vmin == vmax or len(distinct) < 1000:
            fail(f"{rel}: degenerate series ({len(distinct)} distinct values)")
        if above / n < 0.01:
            fail(f"{rel}: fewer than 1% of values above 65535; width not justified")
        # Stats sidecar cross-check (validation only).
        sl = open(os.path.join(ddir, f"{p['ordinal']}_{p['individual']}_summary_stats.txt"), encoding="utf-8").read().splitlines()
        sd = dict(zip([k.strip() for k in sl[0].split("\t")], [v.strip() for v in sl[1].split("\t")]))
        gb_ratio = sum(stored) / (float(sd["Gb"]) * 1e9)
        srt = sorted(stored, reverse=True)
        half, acc, n50 = sum(srt) / 2.0, 0, 0
        for v in srt:
            acc += v
            if acc >= half:
                n50 = v
                break
        n50_ratio = n50 / int(sd["read_N50"])
        if not (0.85 <= gb_ratio <= 1.15 and 0.85 <= n50_ratio <= 1.15):
            fail(f"{rel}: stats sidecar cross-check failed (Gb {gb_ratio:.4f}, N50 {n50_ratio:.4f})")
        print(f"ok {p['ordinal']} {p['individual']} values={n} rows={rows} zeros={zeros} min={vmin} max={vmax} "
              f">65535={above / n:.3f} Gb_ratio={gb_ratio:.4f} N50_ratio={n50_ratio:.4f}", flush=True)
        individuals.add(p["individual"])
        total_bytes += size
        counts.append(n)
    if len(individuals) != EXPECTED_FILES:
        fail(f"{len(individuals)} individuals")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    counts.sort()
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if sum(counts) < 10000 or median < 1000:
        fail("floors not met")
    print(f"verify_ok samples={len(index)} values={sum(counts)} bytes={total_bytes} median_values={median}")


if __name__ == "__main__":
    main()
