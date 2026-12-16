#!/usr/bin/env python3
"""Independent re-derivation and checks for encode_roadmap_chromhmm18_state_bins_u8.

Deliberately does not import scripts/bigbed.py or build_samples.py.  The
bigBed is re-decoded by walking the full data section sequentially as
back-to-back zlib streams from fullDataOffset+8 to fullIndexOffset (the R-tree
is not used), with an independently written chromosome B+ tree reader.  The
same grid policy as build.sh is applied (floor(size/200) bins per
chromosome, chr1..chr22, chrX in karyotype order; a final segment ending at
the chromosome size has its partial tail bin dropped).  Each rebuilt sample
must be byte-identical to the one on disk.

Also checks: sources.tsv (40 rows) and local md5s, samples.jsonl fields,
manifest sample_count / total_size_bytes, value range 1..18, per-sample
non-degeneracy (>= 12 distinct states, mode share < 0.95, >= 50,000 runs),
and no two samples identical.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "encode_roadmap_chromhmm18_state_bins_u8"
SERIES_ID = "chromhmm18_state_u8"
EXPECTED_SAMPLES = 40
BIN = 200
ORDER = ["chr%d" % i for i in range(1, 23)] + ["chrX"]
HG19_SIZES = [249250621, 243199373, 198022430, 191154276, 180915260, 171115067, 159138663,
              146364022, 141213431, 135534747, 135006516, 133851895, 115169878, 107349540,
              102531392, 90354753, 81195210, 78077248, 59128983, 63025520, 48129895,
              51304566, 155270560]
STATE_NAMES = ["TssA", "TssFlnk", "TssFlnkU", "TssFlnkD", "Tx", "TxWk", "EnhG1", "EnhG2",
               "EnhA1", "EnhA2", "EnhWk", "ZNF/Rpts", "Het", "TssBiv", "EnhBiv", "ReprPC",
               "ReprPCWk", "Quies"]
LABEL = {("%d_%s" % (i + 1, n)).encode(): i + 1 for i, n in enumerate(STATE_NAMES)}
TOTAL_BINS = sum(s // BIN for s in HG19_SIZES)


def fail(msg: str) -> None:
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def chrom_table(buf: bytes, tree_off: int) -> dict[int, tuple[str, int]]:
    magic, _b, ksz, vsz, cnt, _ = struct.unpack("<IIIIQQ", buf[tree_off:tree_off + 32])
    if magic != 0x78CA8C91 or vsz != 8:
        fail("chrom tree header")
    table: dict[int, tuple[str, int]] = {}
    stack = [tree_off + 32]
    while stack:
        node = stack.pop()
        leaf, _r, n = struct.unpack("<BBH", buf[node:node + 4])
        rec = ksz + 8
        for i in range(n):
            o = node + 4 + i * rec
            key = buf[o:o + ksz].split(b"\x00")[0].decode()
            if leaf:
                cid, size = struct.unpack("<II", buf[o + ksz:o + ksz + 8])
                table[cid] = (key, size)
            else:
                stack.append(struct.unpack("<Q", buf[o + ksz:o + ksz + 8])[0])
    if len(table) != cnt:
        fail("chrom tree count")
    return table


def blocks(buf: bytes, start: int, end: int):
    mv = memoryview(buf)
    p = start
    while p < end:
        d = zlib.decompressobj()
        parts = []
        while not d.eof:
            if p >= end:
                fail("zlib stream runs past the data section")
            chunk = mv[p:min(p + 65536, end)]
            p += len(chunk)
            parts.append(d.decompress(chunk))
        p -= len(d.unused_data)
        parts.append(d.flush())
        yield b"".join(parts)
    if p != end:
        fail("data section not exactly consumed")


def rederive(path: Path) -> bytes:
    buf = path.read_bytes()
    if struct.unpack("<I", buf[:4])[0] != 0x8789F2EB:
        fail(f"{path.name}: not a little-endian bigBed")
    _m, _v, _z, tree_off, data_off, index_off = struct.unpack("<IHHQQQ", buf[:32])
    ubs = struct.unpack("<I", buf[52:56])[0]
    if ubs == 0:
        fail(f"{path.name}: uncompressed bigBed not expected")
    table = chrom_table(buf, tree_off)
    sizes = {name: size for name, size in table.values()}
    for name, size in zip(ORDER, HG19_SIZES):
        if sizes.get(name) != size:
            fail(f"{path.name}: {name} size {sizes.get(name)} != hg19 {size}")
    if set(sizes) - set(ORDER) - {"chrY", "chrM"}:
        fail(f"{path.name}: unexpected chromosomes")
    declared = struct.unpack("<Q", buf[data_off:data_off + 8])[0]
    tracks: dict[str, list[bytes]] = {n: [] for n in ORDER}
    cursor: dict[str, int] = {}
    nrec = 0
    for blk in blocks(buf, data_off + 8, index_off):
        p = 0
        while p < len(blk):
            cid, s, e = struct.unpack_from("<III", blk, p)
            z = blk.index(b"\x00", p + 12)
            cols = blk[p + 12:z].split(b"\t")
            p = z + 1
            nrec += 1
            name, size = table[cid]
            st = LABEL.get(cols[0])
            if st is None:
                fail(f"{path.name}: unknown label {cols[0]!r}")
            if name not in tracks:
                continue
            if s != cursor.get(name, 0) or s % BIN or e <= s:
                fail(f"{path.name}: {name} not tiled at {s}")
            cursor[name] = e
            if e % BIN:
                if e != size:
                    fail(f"{path.name}: {name} end {e} off grid")
                e -= e % BIN
            if e > s:
                tracks[name].append(bytes([st]) * ((e - s) // BIN))
    if nrec != declared:
        fail(f"{path.name}: {nrec} records vs declared {declared}")
    out = []
    for name, size in zip(ORDER, HG19_SIZES):
        t = b"".join(tracks[name])
        if len(t) != size // BIN:
            fail(f"{path.name}: {name} has {len(t)} bins, expected {size // BIN}")
        out.append(t)
    return b"".join(out)


def manifest_series(recipe_dir: Path) -> dict:
    text = (recipe_dir / "manifest.toml").read_text()
    try:
        import tomllib
        man = tomllib.loads(text)
        for s in man["series"]:
            if s["id"] == SERIES_ID:
                return s
    except ModuleNotFoundError:
        block = text.split('id = "%s"' % SERIES_ID, 1)[1]
        return {k: int(re.search(r"^%s = (\d+)" % k, block, re.M).group(1))
                for k in ("sample_count", "total_size_bytes")}
    fail("series missing from manifest")
    return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    root = a.data_root
    with open(a.recipe_dir / "sources.tsv") as fh:
        lines = fh.read().splitlines()
    srcs = [dict(zip(lines[0].split("\t"), ln.split("\t"))) for ln in lines[1:]]
    if len(srcs) != EXPECTED_SAMPLES:
        fail(f"sources.tsv has {len(srcs)} rows")
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    if len(rows) != EXPECTED_SAMPLES:
        fail(f"index has {len(rows)} rows")
    on_disk = sorted((root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if len(on_disk) != EXPECTED_SAMPLES:
        fail(f"{len(on_disk)} files in sample dir")
    by_acc = {r["file_accession"]: r for r in rows}
    hashes = set()
    total = 0
    agg = collections.Counter()
    for src in srcs:
        acc = src["file_accession"]
        row = by_acc.get(acc)
        if row is None:
            fail(f"{acc} missing from index")
        bb = root / "downloads" / DATASET_ID / f"{acc}.bigBed"
        if hashlib.md5(bb.read_bytes()).hexdigest() != src["md5sum"]:
            fail(f"{acc}: local md5 mismatch")
        want_path = f"samples/{DATASET_ID}/{SERIES_ID}/{src['epigenome']}_{acc}.u8"
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": want_path,
                 "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                 "element_size_bytes": 1, "sample_size_bytes": TOTAL_BINS, "value_count": TOTAL_BINS,
                 "epigenome": src["epigenome"], "annotation": src["annotation"]}
        for k, v in fixed.items():
            if row.get(k) != v:
                fail(f"{acc}: index {k}={row.get(k)!r}, expected {v!r}")
        data = (root / want_path).read_bytes()
        again = rederive(bb)
        if data != again:
            fail(f"{acc}: sample bytes differ from independent re-derivation")
        h = hashlib.sha256(data).hexdigest()
        if h != row["sha256"]:
            fail(f"{acc}: sha256 mismatch with index")
        if h in hashes:
            fail(f"{acc}: duplicate sample content")
        hashes.add(h)
        cnt = collections.Counter(data)
        lo, hi = min(cnt), max(cnt)
        if lo < 1 or hi > 18 or (row["min"], row["max"]) != (lo, hi):
            fail(f"{acc}: value range {lo}..{hi} (index {row['min']}..{row['max']})")
        mode_share = cnt.most_common(1)[0][1] / len(data)
        if abs(mode_share - row["mode_share"]) > 1e-6:
            fail(f"{acc}: mode_share mismatch")
        runs = 1 + sum(1 for x, y in zip(data, data[1:]) if x != y)
        if len(cnt) < 12 or mode_share >= 0.95 or runs < 50000:
            fail(f"{acc}: degenerate (distinct={len(cnt)} mode_share={mode_share:.4f} runs={runs})")
        agg.update(cnt)
        total += len(data)
        print(f"ok {src['epigenome']} {acc} distinct={len(cnt)} mode_share={mode_share:.4f} runs={runs}")
    ms = manifest_series(a.recipe_dir)
    if ms["sample_count"] != EXPECTED_SAMPLES or ms["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
             f"!= realized {EXPECTED_SAMPLES}/{total}")
    print(f"verify ok samples={EXPECTED_SAMPLES} bytes={total} "
          f"quiescent_fraction={agg[18] / total:.4f} distinct_states={len(agg)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
