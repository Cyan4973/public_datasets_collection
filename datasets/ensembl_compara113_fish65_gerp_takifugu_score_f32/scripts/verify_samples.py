#!/usr/bin/env python3
"""Independent re-derivation of the GERP RS chromosome samples.

Deliberately does not import bigwig.py.  It re-checks the download's size and
MD5 against the pinned values and the fetched MD5SUM, re-parses the header and
chrom B+ tree with its own code, locates each chromosome's blocks by a
top-down R-tree overlap query (instead of enumerating and tiling every leaf),
decodes blocks with struct.iter_unpack, and compares the result
byte-for-byte with the emitted sample.  It also checks the sample index and
manifest totals and rejects constant or degenerate samples.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "ensembl_compara113_fish65_gerp_takifugu_score_f32"
SERIES_ID = "gerp_rs_score_f32"
FILE = "gerp_conservation_scores.takifugu_rubripes.fTakRub1.2.bw"
SIZE = 193409026
MD5 = "e62012aa91f6b5d685595d7fb9d515ef"
CHROMS = [str(i) for i in range(1, 23)]
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def chrom_table(blob: bytes) -> dict[str, tuple[int, int]]:
    magic, _ver, _nzoom, ctree = struct.unpack_from("<IHHQ", blob, 0)
    if magic != 0x888FFC26:
        fail("bigWig magic")
    bmagic, _bs, ksize, vsize, nitems, _r = struct.unpack_from("<IIIIQQ", blob, ctree)
    if bmagic != 0x78CA8C91 or vsize != 8:
        fail("chrom tree header")
    out = {}
    stack = [ctree + 32]
    while stack:
        node = stack.pop()
        leaf, _x, cnt = struct.unpack_from("<BBH", blob, node)
        p = node + 4
        for _ in range(cnt):
            key = blob[p:p + ksize].split(b"\x00", 1)[0].decode("ascii")
            p += ksize
            if leaf:
                out[key] = struct.unpack_from("<II", blob, p)
            else:
                stack.append(struct.unpack_from("<Q", blob, p)[0])
            p += 8
    if len(out) != nitems:
        fail("chrom tree item count")
    return out


def rtree_query(blob: bytes, index_off: int, cid: int) -> list[tuple[int, int]]:
    if struct.unpack_from("<I", blob, index_off)[0] != 0x2468ACE0:
        fail("cirTree magic")
    q0, q1 = (cid, 0), (cid, 0xFFFFFFFF)
    hits = []
    stack = [index_off + 48]
    while stack:
        node = stack.pop()
        leaf, _x, cnt = struct.unpack_from("<BBH", blob, node)
        p = node + 4
        for _ in range(cnt):
            if leaf:
                c0, b0, c1, b1, off, size = struct.unpack_from("<IIIIQQ", blob, p)
                p += 32
                if (c0, b0) <= q1 and (c1, b1) >= q0:
                    if c0 != cid or c1 != cid:
                        fail("block shared between chromosomes")
                    hits.append((off, size))
            else:
                c0, b0, c1, b1, child = struct.unpack_from("<IIIIQ", blob, p)
                p += 24
                if (c0, b0) <= q1 and (c1, b1) >= q0:
                    stack.append(child)
    return sorted(hits)


def rederive(blob: bytes, index_off: int, data_off: int, cid: int, csize: int) -> tuple[bytes, int, int, int]:
    blocks = rtree_query(blob, index_off, cid)
    if not blocks:
        fail(f"chromId {cid}: no blocks")
    out = bytearray()
    last_end = 0
    covered = zero_len = 0
    pos = blocks[0][0]
    for off, size in blocks:
        if off != pos or not (data_off < off and off + size <= index_off):
            fail(f"chromId {cid}: gap/overlap or block outside data section at {off}")
        pos = off + size
        sec = zlib.decompress(blob[off:off + size])
        c, _s0, _e0, _step, _span, typ, _r, cnt = struct.unpack_from("<IIIIIBBH", sec, 0)
        if c != cid or typ != 1 or len(sec) != 24 + 12 * cnt:
            fail(f"chromId {cid}: bad section at {off} (chrom {c}, type {typ}, count {cnt})")
        for s, e, v in struct.iter_unpack("<IIf", sec[24:]):
            if s < last_end or e < s or e > csize:
                fail(f"chromId {cid}: interval order at {s}-{e}")
            if e == s:  # Ensembl chunk-boundary artefact; value kept, as in build
                zero_len += 1
            if not math.isfinite(v):
                fail(f"chromId {cid}: non-finite value")
            last_end = e
            covered += e - s
            out += struct.pack("<f", v)
    return bytes(out), len(blocks), covered, zero_len


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe_dir, root = Path(args.recipe_dir), Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES_ID}:
        fail(f"unexpected manifest series {sorted(series)}")

    src = dl / FILE
    blob = src.read_bytes()
    if len(blob) != SIZE or hashlib.md5(blob).hexdigest() != MD5:
        fail("downloaded bigWig size/md5 differ from pin")
    listed = [l.split()[0] for l in (dl / "MD5SUM").read_text().splitlines() if l.endswith(FILE)]
    if listed != [MD5]:
        fail("MD5SUM entry differs from pin")

    full_data_off, full_index_off = struct.unpack_from("<QQ", blob, 16)
    table = chrom_table(blob)
    scaffolds = [n for n in table if n not in CHROMS]
    if len(table) != 50 or any(not n.startswith("CAAJGN0200000") for n in scaffolds):
        fail("chrom tree inventory differs from 22 chromosomes + 28 CAAJGN scaffolds")

    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l]
    by_chrom = {}
    for r in rows:
        missing = INDEX_KEYS - set(r)
        if missing:
            fail(f"index row missing {sorted(missing)}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r.get("float_format")) != (
                DATASET_ID, SERIES_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"index row fields {r['sample_path']}")
        if r["chrom"] in by_chrom:
            fail(f"duplicate chrom {r['chrom']}")
        by_chrom[r["chrom"]] = r
    if sorted(by_chrom) != sorted(CHROMS):
        fail(f"index chromosomes {sorted(by_chrom)} differ from 1..22 (scaffolds must be excluded)")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory contents differ from index")

    total_bytes = total_values = total_zero_len = 0
    hashes = set()
    for name in CHROMS:
        r = by_chrom[name]
        cid, csize = table[name]
        if r["chrom_id"] != cid:
            fail(f"chrom {name}: chromId {r['chrom_id']} != tree {cid}")
        want, nblk, covered, zero_len = rederive(blob, full_index_off, full_data_off, cid, csize)
        sample = (root / r["sample_path"]).read_bytes()
        if sample != want:
            fail(f"chrom {name}: sample bytes differ from independent re-derivation")
        n = len(sample) // 4
        if n != r["value_count"] or len(sample) != r["sample_size_bytes"] or nblk != r["blocks"] \
                or covered != r["covered_bp"] or zero_len != r["zero_length_items"]:
            fail(f"chrom {name}: index counts")
        if hashlib.sha256(sample).hexdigest() != r["sha256"]:
            fail(f"chrom {name}: sha256")
        vals = [v for (v,) in struct.iter_unpack("<f", sample)]
        counts = collections.Counter(sample[i:i + 4] for i in range(0, len(sample), 4))
        mode_n = counts.most_common(1)[0][1]
        zero = sum(1 for v in vals if v == 0.0)
        if min(vals) != r["min"] or max(vals) != r["max"]:
            fail(f"chrom {name}: min/max")
        if round(zero / n, 6) != r["zero_fraction"] or round(mode_n / n, 6) != r["mode_fraction"]:
            fail(f"chrom {name}: zero/mode fraction")
        if n < 1000 or len(counts) < 100 or mode_n / n > 0.5 or zero / n > 0.5 or min(vals) == max(vals):
            fail(f"chrom {name}: degenerate sample (n={n}, distinct={len(counts)}, "
                 f"mode={mode_n / n:.3f}, zero={zero / n:.3f})")
        if zero_len > 50:
            fail(f"chrom {name}: {zero_len} zero-length items")
        total_zero_len += zero_len
        if r["sha256"] in hashes:
            fail(f"chrom {name}: duplicate sample content")
        hashes.add(r["sha256"])
        total_bytes += len(sample)
        total_values += n
        print(f"ok chr{name} chromId={cid} values={n} blocks={nblk} covered_bp={covered} "
              f"distinct={len(counts)} mode={mode_n / n:.4f} zero={zero / n:.4f}")

    ser = series[SERIES_ID]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest totals sample_count={ser['sample_count']} total_size_bytes={ser['total_size_bytes']} "
             f"vs realized {len(rows)} / {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB cap")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} zero_length_items={total_zero_len}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
