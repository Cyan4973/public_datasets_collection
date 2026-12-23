#!/usr/bin/env python3
"""Independent verifier for ensemblplants_rel63_oryza_sativa_eva_vcf_variant_pos_u32.

Re-derives every sample from the local VCF with a separate decoder (manual
BGZF block walk with zlib + per-block CRC32/ISIZE checks, find()-based column
slicing instead of gzip + split) and checks:
  - sample bytes equal the re-derived POS arrays, sha256 equal index + pins
  - every record carries the EVA flag; only chromosomes 1-12 present (others counted)
  - per chromosome: contiguous block, non-decreasing POS, 1 <= POS <= length,
    record count == pinned CSI count, >= 1000 values, not constant, max > 65535
  - index rows have the required fields/types; manifest sample_count and
    total_size_bytes equal the realized output
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib
from array import array

DATASET_ID = "ensemblplants_rel63_oryza_sativa_eva_vcf_variant_pos_u32"
SERIES_ID = "variant_pos_u32"
NUCLEAR = [str(i) for i in range(1, 13)]
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def bgzf_payloads(path: str):
    """Yield decompressed BGZF block payloads, validating header, CRC32 and ISIZE."""
    with open(path, "rb") as fh:
        n = 0
        while True:
            hdr = fh.read(18)
            if not hdr:
                break
            if len(hdr) < 18 or hdr[:4] != b"\x1f\x8b\x08\x04" or hdr[12:14] != b"BC":
                fail(f"bad BGZF header at block {n}")
            xlen = struct.unpack_from("<H", hdr, 10)[0]
            bsize = struct.unpack_from("<H", hdr, 16)[0] + 1
            if xlen != 6:
                fail(f"unexpected BGZF XLEN {xlen} at block {n}")
            rest = fh.read(bsize - 18)
            if len(rest) != bsize - 18:
                fail(f"truncated BGZF block {n}")
            payload = zlib.decompress(rest[:-8], -15)
            crc, isize = struct.unpack_from("<II", rest, len(rest) - 8)
            if isize != len(payload) or crc != (zlib.crc32(payload) & 0xFFFFFFFF):
                fail(f"BGZF CRC/ISIZE mismatch in block {n}")
            n += 1
            yield payload
        if n == 0:
            fail("empty BGZF file")


def derive(vcf: str, lengths: dict[str, int], sink=None):
    """Re-derive POS arrays per nuclear chromosome.

    If sink is None, returns ({chrom: bytes}, counters); otherwise calls
    sink(chrom, array) as each chromosome block completes.
    """
    out: dict[str, bytes] = {}
    emit = sink or (lambda c, a: out.__setitem__(c, a.tobytes()))
    counters = {"records": 0, "header_lines": 0, "other": {}}
    seen: set[str] = set()
    cur_chrom = None
    cur = None
    prev = 0
    carry = b""

    def handle(line: bytes):
        nonlocal cur_chrom, cur, prev
        if line[:1] == b"#":
            if counters["records"]:
                fail("header line after records")
            counters["header_lines"] += 1
            return
        t1 = line.find(b"\t")
        t2 = line.find(b"\t", t1 + 1)
        t7 = line.rfind(b"\t")
        if t1 <= 0 or t2 <= t1 or line.count(b"\t") != 7:
            fail(f"malformed record {counters['records'] + 1}: {line[:80]!r}")
        counters["records"] += 1
        flags = line[t7 + 1:].split(b";")
        if b"EVA" not in flags:
            fail(f"record {counters['records']} lacks EVA flag")
        chrom = line[:t1].decode()
        if chrom != cur_chrom:
            if cur is not None:
                emit(cur_chrom, cur)
            if chrom in seen:
                fail(f"chromosome {chrom} not contiguous")
            seen.add(chrom)
            cur_chrom = chrom
            cur = array("I") if chrom in lengths else None
            prev = 0
        if cur is None:
            counters["other"][chrom] = counters["other"].get(chrom, 0) + 1
            return
        pos = int(line[t1 + 1:t2])
        if not 1 <= pos <= lengths[chrom]:
            fail(f"chrom {chrom} POS {pos} out of range")
        if pos < prev:
            fail(f"chrom {chrom} POS decreases {prev}->{pos}")
        prev = pos
        cur.append(pos)

    for payload in bgzf_payloads(vcf):
        buf = carry + payload
        lines = buf.split(b"\n")
        carry = lines.pop()
        for line in lines:
            if line:
                handle(line)
    if carry:
        handle(carry)
    if cur is not None:
        emit(cur_chrom, cur)
    return out, counters


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = args.data_root
    manifest = tomllib.loads(open(os.path.join(args.recipe_dir, "manifest.toml"), encoding="utf-8").read())
    table = {}
    for line in open(os.path.join(args.recipe_dir, "scripts", "chromosomes.tsv"), encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        p = line.rstrip("\n").split("\t") + [""] * 6
        table[p[0]] = {"length": int(p[1]), "records": int(p[2]), "sha256": p[5].strip().strip("-")}
    if list(table) != NUCLEAR:
        fail("chromosomes.tsv must list 1..12")

    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(index_path, encoding="utf-8") if l.strip()]
    if len(rows) != 12:
        fail(f"index has {len(rows)} rows, expected 12")
    by_chrom = {}
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES_ID, "uint", 32, "little", 4):
            fail(f"index row fields wrong: {r}")
        path = os.path.join(root, r["sample_path"])
        if os.path.getsize(path) != r["sample_size_bytes"] or r["sample_size_bytes"] != 4 * r["value_count"]:
            fail(f"size mismatch for {r['sample_path']}")
        by_chrom[r["chromosome"]] = r
    if sorted(by_chrom) != sorted(NUCLEAR):
        fail(f"index chromosomes {sorted(by_chrom)}")

    vcf = os.path.join(root, "downloads", DATASET_ID, "oryza_sativa.vcf.gz")
    checked = []

    def sink(chrom: str, arr: array) -> None:
        if chrom not in by_chrom:
            fail(f"derived chromosome {chrom} has no index row")
        r = by_chrom[chrom]
        n = len(arr)
        if n != table[chrom]["records"]:
            fail(f"chrom {chrom}: {n} records != pinned CSI count {table[chrom]['records']}")
        if n < 1000:
            fail(f"chrom {chrom}: {n} < 1000 values")
        lo, hi = min(arr), max(arr)
        if lo == hi:
            fail(f"chrom {chrom}: constant series")
        if hi <= 65535:
            fail(f"chrom {chrom}: max {hi} never leaves the 16-bit range")
        if (r.get("min"), r.get("max")) != (lo, hi):
            fail(f"chrom {chrom}: index min/max {(r.get('min'), r.get('max'))} != {(lo, hi)}")
        if sys.byteorder != "little":
            arr.byteswap()
        raw = arr.tobytes()
        with open(os.path.join(root, r["sample_path"]), "rb") as fh:
            if fh.read() != raw:
                fail(f"chrom {chrom}: sample bytes differ from re-derived POS array")
        digest = hashlib.sha256(raw).hexdigest()
        if r.get("sha256") != digest:
            fail(f"chrom {chrom}: index sha256 mismatch")
        if table[chrom]["sha256"] and table[chrom]["sha256"] != digest:
            fail(f"chrom {chrom}: pinned sha256 mismatch")
        checked.append((chrom, n))
        print(f"verified chrom={chrom} values={n} min={lo} max={hi} sha256={digest}")

    _, counters = derive(vcf, {c: table[c]["length"] for c in NUCLEAR}, sink)
    if sorted(c for c, _ in checked) != sorted(NUCLEAR):
        fail(f"derived chromosomes {checked}")
    if counters["other"]:
        fail(f"records off chromosomes 1-12 present: {counters['other']} (pinned expectation 0)")
    total_values = sum(n for _, n in checked)
    if counters["records"] != total_values:
        fail("record count mismatch")

    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != 4 * total_values:
        fail(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} != {len(rows)}/{4 * total_values}")
    if sum(r["sample_size_bytes"] for r in rows) != 4 * total_values:
        fail("index byte total mismatch")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={4 * total_values} records={counters['records']}")


if __name__ == "__main__":
    main()
