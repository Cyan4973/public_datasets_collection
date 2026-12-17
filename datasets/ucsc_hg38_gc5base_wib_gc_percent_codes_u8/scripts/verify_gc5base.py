#!/usr/bin/env python3
"""Independent verifier for ucsc_hg38_gc5base_wib_gc_percent_codes_u8.

Shares no code with gc5base_wib.py.  It re-parses the wiggle table with csv,
re-derives each main chromosome's .wib byte range from the table alone (the
union of its rows, which must be offset-contiguous), re-slices the downloaded
per-chromosome range files, and checks every emitted sample byte-for-byte,
every block (no-data count and sumData truncation window, via a per-code
histogram rather than a running sum), every auxiliary value, every index row,
the manifest totals, and stray files.  Missing-value policy (same as build):
code 128 (WIG_NO_DATA) is kept in place; its count per block must equal
count - validCount.  It rejects constant or degenerate samples: every sample
must contain all six full-window lattice codes 0/25/50/76/101/127, at least 6
distinct codes, and a mode share below 0.95.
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
from collections import Counter
from pathlib import Path

DATASET_ID = "ucsc_hg38_gc5base_wib_gc_percent_codes_u8"
CHROMS = tuple([f"chr{i}" for i in range(1, 23)] + ["chrX", "chrY"])
TABLE_NAME = "hg38.gc5Base.wig.gz"
TABLE_SHA256 = "63c945a68de779d7b6d621b63fb39c1f4030d2d008f2e4ec4f4739f8c9315412"
NO_DATA = 128
LATTICE = (0, 25, 50, 76, 101, 127)  # trunc(127*p/100) for p = 0,20,40,60,80,100
PRIMARY = "gc5base_wib_code_u8"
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


_ENC: dict = {}


def code_to_values(lower: float, drange: float) -> dict:
    """code -> list of admissible GC percents 100*j/k (k <= 5) that encode to it."""
    key = (lower, drange)
    if key not in _ENC:
        m: dict = {}
        seen = set()
        for k in (5, 4, 3, 2, 1):
            for j in range(k + 1):
                pct = 100.0 * j / k
                if round(pct, 9) in seen:
                    continue
                seen.add(round(pct, 9))
                if pct < lower - 1e-9 or pct > lower + drange + 1e-9 or drange <= 0:
                    continue
                code = int(127.0 * (pct - lower) / drange + 1e-9)
                m.setdefault(min(code, 127), []).append(pct)
        _ENC[key] = m
    return _ENC[key]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--skip-table-sha", action="store_true", help="self-test only")
    a = ap.parse_args()
    root = Path(a.data_root)
    dl = root / "downloads" / DATASET_ID
    table = dl / TABLE_NAME
    if not table.is_file():
        fail(f"missing {table}")
    if not a.skip_table_sha and sha256_file(table) != TABLE_SHA256:
        fail("wiggle table SHA-256 mismatch")

    # --- table, csv reader -----------------------------------------------------
    blocks: dict[str, list[tuple]] = {c: [] for c in CHROMS}
    with gzip.open(table, "rb") as gz:
        reader = csv.reader(io.TextIOWrapper(gz, encoding="ascii", newline=""), delimiter="\t",
                            quoting=csv.QUOTE_NONE)
        for rec in reader:
            if len(rec) != 13:
                fail(f"table row with {len(rec)} fields")
            if rec[0] in blocks:
                # (start, end, span, count, offset, lower, drange, valid, sumData)
                blocks[rec[0]].append((int(rec[1]), int(rec[2]), int(rec[4]), int(rec[5]), int(rec[6]),
                                       float(rec[8]), float(rec[9]), int(rec[10]), float(rec[11])))

    man = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    series_by_id = {s["id"]: s for s in man["series"]}

    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    if not idx_path.is_file():
        fail(f"missing {idx_path}")
    index = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key = {}
    for row in index:
        if row.get("dataset_id") != DATASET_ID:
            fail(f"bad dataset_id in index row {row.get('sample_path')}")
        key = (row["series_id"], Path(row["sample_path"]).stem)
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = row
    expected_keys = {(s, c) for s in [PRIMARY, *AUX_FMT] for c in CHROMS}
    if set(by_key) != expected_keys:
        fail(f"index keys differ from expectation: extra={sorted(set(by_key) - expected_keys)[:5]} "
             f"missing={sorted(expected_keys - set(by_key))[:5]}")

    # stray files
    for sid in [PRIMARY, *AUX_FMT]:
        d = root / "samples" / DATASET_ID / sid
        names = sorted(p.name for p in d.iterdir()) if d.is_dir() else []
        if names != sorted(f"{c}.bin" for c in CHROMS):
            fail(f"{sid}: sample files {names[:5]}... do not match the 24 chromosomes")

    totals = {sid: [0, 0] for sid in [PRIMARY, *AUX_FMT]}
    grand_hist = [0] * 256
    for chrom in CHROMS:
        bl = blocks[chrom]
        if not bl:
            fail(f"{chrom}: no table rows")
        bl.sort(key=lambda b: b[4])
        first_off = bl[0][4]
        length = 0
        for k, b in enumerate(bl):
            start, end, span, count, offset, lower, drange, valid, sdata = b
            if span != 5 or end - start != 5 * count or not 1 <= count <= 1024:
                fail(f"{chrom}: malformed row at {start}")
            if offset != first_off + length:
                fail(f"{chrom}: .wib offsets not contiguous at {start}")
            if k and start < bl[k - 1][1]:
                fail(f"{chrom}: genomic order broken at {start}")
            length += count
        src = (dl / "wib" / f"{chrom}.wib.bin").read_bytes()
        if len(src) != length:
            fail(f"{chrom}: range file {len(src)} bytes, table says {length}")
        sample_path = root / "samples" / DATASET_ID / PRIMARY / f"{chrom}.bin"
        sample = sample_path.read_bytes()
        if sample != src:
            fail(f"{chrom}: sample differs from the .wib range")
        # per-block checks via per-code histogram
        pos = 0
        chist: Counter = Counter()
        for b in bl:
            start, end, span, count, offset, lower, drange, valid, sdata = b
            seg = sample[pos:pos + count]
            pos += count
            h = Counter(seg)
            chist.update(h)
            if any(c > NO_DATA for c in h):
                fail(f"{chrom}:{start} code above 128")
            if h.get(NO_DATA, 0) != count - valid:
                fail(f"{chrom}:{start} no-data bytes {h.get(NO_DATA, 0)} != count-validCount {count - valid}")
            lo = sum(n * (lower + drange * c / 127.0) for c, n in h.items() if c != NO_DATA)
            hi = lo + valid * drange / 127.0
            tol = 0.06 + 1e-6 * abs(sdata)
            if sdata < lo - tol or sdata > hi + tol:
                fail(f"{chrom}:{start} sumData {sdata} outside [{lo:.3f}, {hi:.3f}]")
            # tight check, forward direction: encode every admissible GC fraction
            # with this block's scale and see which code each lands on
            enc = code_to_values(lower, drange)
            exact = 0.0
            wide = tol
            for c, n in h.items():
                if c == NO_DATA:
                    continue
                vs = enc.get(c, [])
                if len(vs) == 1:
                    exact += n * vs[0]
                    if abs(vs[0] / 20.0 - round(vs[0] / 20.0)) > 1e-9:
                        wide += 0.05 * n  # partial window (fewer than 5 counted bases)
                else:
                    exact += n * (lower + drange * c / 127.0)
                    wide += n * drange / 127.0
            if abs(exact - sdata) > wide:
                fail(f"{chrom}:{start} sumData {sdata} != snapped GC sum {exact:.3f} (tol {wide:.3f})")
        if pos != len(sample):
            fail(f"{chrom}: blocks cover {pos} of {len(sample)} bytes")
        hist = [chist.get(c, 0) for c in range(256)]
        for c in range(256):
            grand_hist[c] += hist[c]
        present = [c for c in range(256) if hist[c]]
        if len(present) < 6 or any(hist[c] == 0 for c in LATTICE):
            fail(f"{chrom}: degenerate code set {present}")
        mode_share = max(hist) / len(sample)
        if mode_share >= 0.95:
            fail(f"{chrom}: mode share {mode_share:.3f} >= 0.95")
        row = by_key[(PRIMARY, chrom)]
        want = {"series_id": PRIMARY, "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(sample), "value_count": len(sample),
                "chrom": chrom, "chrom_start": min(b[0] for b in bl), "chrom_end": max(b[1] for b in bl),
                "blocks": len(bl), "wib_offset": first_off, "no_data_count": hist[NO_DATA],
                "min": present[0], "max": present[-1], "distinct_codes": len(present),
                "sha256": hashlib.sha256(sample).hexdigest(),
                "sample_path": f"samples/{DATASET_ID}/{PRIMARY}/{chrom}.bin"}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{chrom}: index {k}={row.get(k)!r} != {v!r}")
        if abs(row.get("mode_share", -1) - mode_share) > 1e-5:
            fail(f"{chrom}: index mode_share mismatch")
        totals[PRIMARY][0] += 1
        totals[PRIMARY][1] += len(sample)
        # auxiliary
        aux_expect = {
            "block_lower_limit_f64": [b[5] for b in bl],
            "block_data_range_f64": [b[6] for b in bl],
            "block_chrom_start_u32": [b[0] for b in bl],
            "block_count_u16": [b[3] for b in bl],
        }
        for sid, (kind, width, ch) in AUX_FMT.items():
            p = root / "samples" / DATASET_ID / sid / f"{chrom}.bin"
            raw = p.read_bytes()
            n = len(raw) // (width // 8)
            if n * (width // 8) != len(raw) or n != len(bl):
                fail(f"{sid}/{chrom}: {len(raw)} bytes for {len(bl)} blocks")
            vals = list(struct.unpack(f"<{n}{ch}", raw))
            if vals != aux_expect[sid]:
                fail(f"{sid}/{chrom}: values differ from table")
            r = by_key[(sid, chrom)]
            if (r.get("value_count") != n or r.get("sample_size_bytes") != len(raw) or r.get("bit_width") != width
                    or r.get("numeric_kind") != kind or r.get("element_size_bytes") != width // 8
                    or r.get("endianness") != "little"):
                fail(f"{sid}/{chrom}: index row mismatch")
            totals[sid][0] += 1
            totals[sid][1] += len(raw)
        print(f"ok {chrom} codes={len(sample)} blocks={len(bl)} no_data={hist[NO_DATA]} "
              f"distinct={len(present)} mode_share={mode_share:.4f}", flush=True)

    for sid, (cnt, size) in totals.items():
        s = series_by_id.get(sid)
        if s is None:
            fail(f"manifest lacks series {sid}")
        if s["sample_count"] != cnt or s["total_size_bytes"] != size:
            fail(f"manifest {sid}: sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                 f"!= realized {cnt}/{size}")
    total = sum(grand_hist)
    share = max(grand_hist) / total
    print(f"primary samples={totals[PRIMARY][0]} values={totals[PRIMARY][1]} no_data={grand_hist[NO_DATA]} "
          f"mode_share={share:.4f}")
    if share >= 0.80:
        print("WARNING: fill warning, one code >= 80% of primary values")
    print("verify_ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
