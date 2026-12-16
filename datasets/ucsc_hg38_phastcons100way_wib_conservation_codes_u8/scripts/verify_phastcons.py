#!/usr/bin/env python3
"""Independent verifier for ucsc_hg38_phastcons100way_wib_conservation_codes_u8.

Shares no code with phastcons_wib.py.  It re-parses the wiggle table with csv,
re-derives the contiguous aligned regions, applies the same policy (split at
WIG_NO_DATA code 128, keep pieces of >= 1000 bases that are not constant),
re-slices the downloaded .wib byte ranges, and checks every emitted sample
byte-for-byte, every auxiliary value, every index row (including the per-sample
code-0 fraction), and the manifest totals.  It rejects constant samples, any
emitted 128 byte, and degenerate code distributions.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import struct
import sys
import tomllib
from collections import defaultdict
from pathlib import Path

DATASET_ID = "ucsc_hg38_phastcons100way_wib_conservation_codes_u8"
CHROMS = ("chr15", "chr16", "chr17", "chr18", "chr19", "chr20", "chr21", "chr22")
TABLE_SHA256 = "83783ee8b543538028f85a6cb201ba30ab7ec1901197cbd0ce337188016c6cb5"
MIN_BASES = 1000
NO_DATA = 128
PRIMARY = "phastcons100way_wib_code_u8"
AUX_FMT = {
    "block_lower_limit_f64": ("float", 64, "d"),
    "block_data_range_f64": ("float", 64, "d"),
    "block_chrom_start_u32": ("uint", 32, "I"),
    "block_count_u16": ("uint", 16, "H"),
}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pieces_without_no_data(codes: bytes) -> list[tuple[int, int]]:
    # independent formulation: scan once, open/close runs on 128 transitions
    if NO_DATA not in codes:
        return [(0, len(codes))]
    out = []
    start = None
    for k, c in enumerate(codes):
        if c == NO_DATA:
            if start is not None:
                out.append((start, k))
                start = None
        elif start is None:
            start = k
    if start is not None:
        out.append((start, len(codes)))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    table = dl / "phastCons100way.txt.gz"
    if sha256_file(table) != TABLE_SHA256:
        fail("wiggle table checksum mismatch")

    by_chrom: dict[str, list[tuple]] = defaultdict(list)
    with gzip.open(table, "rb") as gz:
        reader = csv.reader(io.TextIOWrapper(gz, encoding="ascii", newline=""), delimiter="\t")
        for rec in reader:
            if rec[1] not in CHROMS:
                continue
            # (offset, chromStart, chromEnd, count, lowerLimit, dataRange, validCount, sumData, name)
            by_chrom[rec[1]].append((int(rec[7]), int(rec[2]), int(rec[3]), int(rec[6]),
                                     float(rec[9]), float(rec[10]), int(rec[11]), float(rec[12]), rec[4]))

    expected: dict[tuple[str, str], tuple] = {}
    for chrom in CHROMS:
        blocks = sorted(by_chrom[chrom])
        if not blocks:
            fail(f"no table rows for {chrom}")
        wib = (dl / "wib" / f"{chrom}.wib.bin").read_bytes()
        first = blocks[0][0]
        if len(wib) != blocks[-1][0] + blocks[-1][3] - first:
            fail(f"{chrom}: .wib range length does not match table span")
        groups: list[list[tuple]] = []
        for b in blocks:
            off, start, end, cnt = b[0], b[1], b[2], b[3]
            if end - start != cnt or not 0 < cnt <= 1024:
                fail(f"{b[8]}: bad count/coords")
            if groups:
                prev = groups[-1][-1]
                if off != prev[0] + prev[3]:
                    fail(f"{b[8]}: .wib offsets not contiguous")
                if start == prev[2]:
                    groups[-1].append(b)
                    continue
            groups.append([b])
        kept = 0
        for g in groups:
            codes = wib[g[0][0] - first : g[-1][0] + g[-1][3] - first]
            if len(codes) != sum(b[3] for b in g):
                fail(f"{chrom}:{g[0][1]}: region slice length")
            # block-level semantic check (independent formula: decoded mean vs sumData/validCount)
            for b in g:
                seg = codes[b[0] - g[0][0] : b[0] - g[0][0] + b[3]]
                nd = seg.count(NO_DATA)
                if max(seg) > NO_DATA or nd != b[3] - b[6]:
                    fail(f"{b[8]}: out-of-range codes or WIG_NO_DATA count disagrees with validCount")
                if b[6] == 0:
                    continue
                step = b[5] / 127.0
                mean_true = b[7] / b[6]
                mean_rec = b[4] + step * ((sum(seg) - NO_DATA * nd) / b[6])
                slack = 0.002 + 1e-5 * abs(mean_true) + 0.02 * step + 1e-6
                if not (-slack <= mean_true - mean_rec <= step + slack):
                    fail(f"{b[8]}: decoded mean {mean_rec:.5f} inconsistent with sumData/validCount {mean_true:.5f}")
            gstart = g[0][1]
            for i, j in pieces_without_no_data(codes):
                piece = codes[i:j]
                if j - i < MIN_BASES or len(set(piece)) == 1:
                    continue
                kept += 1
                ps, pe = gstart + i, gstart + j
                pb = [b for b in g if b[1] < pe and b[2] > ps]
                stem = f"{chrom}_{ps:09d}_{pe:09d}"
                meta = (chrom, ps, pe, len(pb))
                expected[(PRIMARY, stem)] = (piece, *meta)
                expected[("block_lower_limit_f64", stem)] = (struct.pack(f"<{len(pb)}d", *[b[4] for b in pb]), *meta)
                expected[("block_data_range_f64", stem)] = (struct.pack(f"<{len(pb)}d", *[b[5] for b in pb]), *meta)
                expected[("block_chrom_start_u32", stem)] = (struct.pack(f"<{len(pb)}I", *[b[1] for b in pb]), *meta)
                expected[("block_count_u16", stem)] = (struct.pack(f"<{len(pb)}H", *[b[3] for b in pb]), *meta)
        print(f"rederived {chrom}: blocks={len(blocks)} groups={len(groups)} kept={kept}")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    seen = set()
    order = []
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    prim_counts: list[int] = []
    hist = [0] * 256
    for line_no, line in enumerate(index_path.read_text(encoding="ascii").splitlines(), 1):
        row = json.loads(line)
        sid = row["series_id"]
        stem = Path(row["sample_path"]).stem
        key = (sid, stem)
        if key not in expected:
            fail(f"index line {line_no}: unexpected sample {key}")
        if key in seen:
            fail(f"index line {line_no}: duplicate sample {key}")
        seen.add(key)
        payload, chrom, start, end, nblocks = expected[key]
        if row["sample_path"] != f"samples/{DATASET_ID}/{sid}/{stem}.bin":
            fail(f"index line {line_no}: sample_path {row['sample_path']}")
        data = (root / row["sample_path"]).read_bytes()
        if data != payload:
            fail(f"{row['sample_path']}: content differs from re-derived source")
        want = {}
        if sid == PRIMARY:
            kind, width = "uint", 8
            vals = data
            if min(vals) == max(vals):
                fail(f"{row['sample_path']}: constant primary sample")
            if max(vals) > 127:
                fail(f"{row['sample_path']}: emitted code {max(vals)} (128 = no data must never be emitted)")
            prim_counts.append(len(data))
            n0 = data.count(b"\x00")
            n127 = data.count(b"\x7f")
            for c in range(128):
                hist[c] += data.count(bytes([c]))
            want["code0_fraction"] = round(n0 / len(data), 6)
            want["code127_fraction"] = round(n127 / len(data), 6)
            order.append((CHROMS.index(chrom), start))
        else:
            kind, width, code = AUX_FMT[sid]
            vals = struct.unpack(f"<{len(data) // (width // 8)}{code}", data)
        esz = width // 8
        want.update({
            "dataset_id": DATASET_ID, "numeric_kind": kind, "bit_width": width, "endianness": "little",
            "element_size_bytes": esz, "sample_size_bytes": len(data), "value_count": len(data) // esz,
            "chrom": chrom, "chrom_start": start, "chrom_end": end, "block_count": nblocks,
            "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(data).hexdigest(),
            "role": "primary" if sid == PRIMARY else "auxiliary",
        })
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"index line {line_no}: {k}={row.get(k)!r} expected {v!r}")
        totals[sid][0] += 1
        totals[sid][1] += len(data)
    if seen != set(expected):
        fail(f"{len(set(expected) - seen)} expected samples missing from index")
    if order != sorted(order):
        fail("primary samples are not in chromosome/genomic order")
    for sid in [PRIMARY, *AUX_FMT]:
        on_disk = {p.stem for p in (root / "samples" / DATASET_ID / sid).glob("*")}
        if on_disk != {s for (q, s) in expected if q == sid}:
            fail(f"{sid}: stray or missing files in samples directory")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    for series in manifest["series"]:
        sid = series["id"]
        if [series["sample_count"], series["total_size_bytes"]] != totals[sid]:
            fail(f"manifest {sid}: declared {series['sample_count']}/{series['total_size_bytes']} realized {totals[sid]}")

    prim_counts.sort()
    m = len(prim_counts)
    median = prim_counts[m // 2] if m % 2 else (prim_counts[m // 2 - 1] + prim_counts[m // 2]) / 2
    total = sum(hist)
    distinct = sum(1 for c in hist if c)
    mode = max(range(256), key=lambda c: hist[c])
    share = hist[mode] / total
    if median < 1000 or total < 10000 or total > 1_000_000_000:
        fail(f"floor/cap: median={median} total={total}")
    if distinct < 100 or share >= 0.95:
        fail(f"degenerate code distribution distinct={distinct} mode={mode} share={share:.4f}")
    if share >= 0.80:
        print(f"WARNING: fill >= 80%: code {mode} holds {share:.4f} of all primary values")
    print(f"primary samples={m} bytes={total} median_values={median} distinct_codes={distinct} "
          f"mode_code={mode} mode_share={share:.4f} code0_fraction={hist[0] / total:.4f} "
          f"code127_fraction={hist[127] / total:.4f}")
    for sid, (n, b) in totals.items():
        print(f"series {sid}: samples={n} bytes={b}")
    print("VERIFY OK")


if __name__ == "__main__":
    main()
