#!/usr/bin/env python3
"""Independent re-derivation of the chr22 RNA-seq RPM samples.

Deliberately does not import bigwig.py.  It re-parses the header and chrom
B+ tree with its own code, locates the chromosome's blocks by a top-down
R-tree overlap query (instead of enumerating and tiling every leaf), decodes
blocks with struct.iter_unpack, and compares the result byte-for-byte with
the emitted sample.  It also checks the sample index, manifest totals, the
per-file STAR RPM lattice (own implementation), and rejects constant or
degenerate samples.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "encode_total_rnaseq_star_unique_plus_signal_rpm_f32"
SERIES_ID = "rnaseq_plus_unique_rpm_chr22_f32"
CHROM = "chr22"
EXPECTED_SAMPLES = 217
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def chrom_lookup(head: bytes, name: str) -> tuple[int, int]:
    magic, ver, nzoom, ctree = struct.unpack_from("<IHHQ", head, 0)
    if magic != 0x888FFC26:
        fail("bigWig magic")
    bmagic, _bs, ksize, vsize, _n, _r = struct.unpack_from("<IIIIQQ", head, ctree)
    if bmagic != 0x78CA8C91 or vsize != 8:
        fail("chrom tree header")
    want = name.encode()
    stack = [ctree + 32]
    while stack:
        node = stack.pop()
        leaf, _x, cnt = struct.unpack_from("<BBH", head, node)
        p = node + 4
        for _ in range(cnt):
            key = head[p:p + ksize].split(b"\x00", 1)[0]
            p += ksize
            if leaf:
                cid, csz = struct.unpack_from("<II", head, p)
                if key == want:
                    return cid, csz
            else:
                stack.append(struct.unpack_from("<Q", head, p)[0])
            p += 8
    fail(f"{name} not in chrom tree")
    raise AssertionError


def rtree_query(index: bytes, index_off: int, cid: int) -> list[tuple[int, int]]:
    magic = struct.unpack_from("<I", index, 0)[0]
    if magic != 0x2468ACE0:
        fail("cirTree magic")
    hits = []
    q0, q1 = (cid, 0), (cid, 0xFFFFFFFF)

    def overlaps(c0, b0, c1, b1):
        return (c0, b0) <= q1 and (c1, b1) >= q0

    stack = [index_off + 48]
    while stack:
        rel = stack.pop() - index_off
        leaf, _x, cnt = struct.unpack_from("<BBH", index, rel)
        p = rel + 4
        for _ in range(cnt):
            if leaf:
                c0, b0, c1, b1, off, size = struct.unpack_from("<IIIIQQ", index, p)
                p += 32
                if overlaps(c0, b0, c1, b1):
                    if c0 != cid or c1 != cid:
                        fail("block shared between chromosomes")
                    hits.append((off, size))
            else:
                c0, b0, c1, b1, child = struct.unpack_from("<IIIIQ", index, p)
                p += 24
                if overlaps(c0, b0, c1, b1):
                    stack.append(child)
    return sorted(hits)


def rederive(d: Path, span_first: int, span_last: int) -> tuple[bytes, int]:
    head = (d / "head.bin").read_bytes()
    index = (d / "index.bin").read_bytes()
    span = (d / f"{CHROM}.bin").read_bytes()
    full_index_off = struct.unpack_from("<Q", head, 24)[0]
    cid, csize = chrom_lookup(head, CHROM)
    blocks = rtree_query(index, full_index_off, cid)
    if not blocks:
        fail(f"{d.name}: no blocks")
    if blocks[0][0] != span_first or blocks[-1][0] + blocks[-1][1] - 1 != span_last:
        fail(f"{d.name}: R-tree query span differs from download plan")
    if len(span) != span_last - span_first + 1:
        fail(f"{d.name}: span file size")
    out = bytearray()
    pos = span_first
    last_end = 0
    for off, size in blocks:
        if off != pos:
            fail(f"{d.name}: gap or overlap between blocks at {off}")
        pos = off + size
        sec = zlib.decompress(span[off - span_first:off - span_first + size])
        c, s0, e0, _step, _span, typ, _r, cnt = struct.unpack_from("<IIIIIBBH", sec, 0)
        if c != cid or typ != 1 or len(sec) != 24 + 12 * cnt:
            fail(f"{d.name}: bad section at {off} (chrom {c}, type {typ}, count {cnt})")
        vals = []
        for s, e, v in struct.iter_unpack("<IIf", sec[24:]):
            if s < last_end or e <= s or e > csize:
                fail(f"{d.name}: interval order at {s}-{e}")
            if not math.isfinite(v) or v <= 0:
                fail(f"{d.name}: bad value {v}")
            last_end = e
            vals.append(v)
        out += struct.pack(f"<{cnt}f", *vals)
    return bytes(out), len(blocks)


def f32_spacing(v: float) -> float:
    m, e = math.frexp(abs(v))
    return math.ldexp(1.0, e - 24)


def lattice_interval(distinct: list[float]) -> tuple[float, float, int]:
    """Feasible step interval of v = f32(round5(k * step)), k >= 1 integer.

    Independent of bigwig.lattice_fit: the step is seeded by the median of
    v / round(v / vmin) over the values with k <= 16, then every distinct value
    contributes the constraint step in [(v - tol)/k, (v + tol)/k] with
    tol = 0.5e-5 (5-decimal text) + half a binary32 spacing.  Refinement uses
    the running interval midpoint, so large k are assigned with a step already
    pinned by smaller k.
    """
    vals = sorted(distinct)
    vmin = vals[0]
    small = [v / round(v / vmin) for v in vals if round(v / vmin) <= 16]
    small.sort()
    step = small[len(small) // 2]
    lo, hi = 0.0, math.inf
    kmax = 0
    for v in vals:  # ascending: k grows, interval narrows as it goes
        mid = step if hi == math.inf else (lo + hi) / 2
        k = round(v / mid)
        if k < 1:
            fail(f"value {v} below one lattice step")
        t = 0.5e-5 + 0.5 * f32_spacing(v) + 1e-12
        lo = max(lo, (v - t) / k)
        hi = min(hi, (v + t) / k)
        if lo > hi:
            fail(f"off RPM lattice at value {v} (k={k})")
        kmax = max(kmax, k)
    return lo, hi, kmax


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

    sources = list(csv.DictReader(open(recipe_dir / "sources.tsv", newline=""), delimiter="\t"))
    if len(sources) != EXPECTED_SAMPLES or len({s["accession"] for s in sources}) != EXPECTED_SAMPLES:
        fail(f"sources.tsv must list {EXPECTED_SAMPLES} distinct accessions")
    if len({s["experiment"] for s in sources}) != EXPECTED_SAMPLES:
        fail("more than one file per experiment")
    if len({s["biosample_term_name"] for s in sources}) != EXPECTED_SAMPLES:
        fail("more than one file per biosample term")

    plan = {}
    with open(dl / "download_plan.tsv", newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            plan[(r["accession"], r["part"])] = r

    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l]
    by_acc = {}
    for r in rows:
        missing = INDEX_KEYS - set(r)
        if missing:
            fail(f"index row missing {sorted(missing)}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r.get("float_format")) != (
                DATASET_ID, SERIES_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"index row fields {r['sample_path']}")
        if r["accession"] in by_acc:
            fail(f"duplicate accession {r['accession']}")
        by_acc[r["accession"]] = r
    if set(by_acc) != {s["accession"] for s in sources}:
        fail("index accessions differ from sources.tsv")

    total_bytes = total_values = 0
    hashes = set()
    for s in sources:
        acc = s["accession"]
        r = by_acc[acc]
        p = plan.get((acc, CHROM))
        if p is None:
            fail(f"{acc}: no {CHROM} entry in download_plan.tsv")
        span_path = dl / acc / f"{CHROM}.bin"
        if hashlib.sha256(span_path.read_bytes()).hexdigest() != p["sha256"]:
            fail(f"{acc}: span sha256 differs from download plan")
        want, nblk = rederive(dl / acc, int(p["first"]), int(p["last"]))
        sample = (root / r["sample_path"]).read_bytes()
        if sample != want:
            fail(f"{acc}: sample bytes differ from independent re-derivation")
        n = len(sample) // 4
        if n != r["value_count"] or len(sample) != r["sample_size_bytes"] or nblk != r["blocks"]:
            fail(f"{acc}: index counts")
        if hashlib.sha256(sample).hexdigest() != r["sha256"]:
            fail(f"{acc}: sha256")
        vals = [v for (v,) in struct.iter_unpack("<f", sample)]
        counts = collections.Counter(sample[i:i + 4] for i in range(0, len(sample), 4))
        mode_n = counts.most_common(1)[0][1]
        zero = sum(1 for v in vals if v == 0.0)
        lo, hi, kmax = lattice_interval(sorted({v for v in vals}))
        if not (lo <= r["rpm_step"] <= hi) or kmax != r["lattice_k_max"]:
            fail(f"{acc}: index rpm_step {r['rpm_step']} / k_max {r['lattice_k_max']} disagree with "
                 f"verifier interval [{lo}, {hi}] / k_max {kmax}")
        if abs(1e6 / ((lo + hi) / 2) - r["implied_unique_reads"]) > 1e-4 * r["implied_unique_reads"]:
            fail(f"{acc}: implied_unique_reads")
        if round(min(vals) / ((lo + hi) / 2)) != 1:
            fail(f"{acc}: smallest value is not one read")
        if min(vals) != r["min"] or max(vals) != r["max"]:
            fail(f"{acc}: min/max")
        if round(zero / n, 6) != r["zero_fraction"] or round(mode_n / n, 6) != r["mode_fraction"]:
            fail(f"{acc}: zero/mode fraction")
        if n < 1000 or len(counts) < 100 or mode_n / n > 0.5 or zero / n > 0.5 or min(vals) == max(vals):
            fail(f"{acc}: degenerate sample (n={n}, distinct={len(counts)}, mode={mode_n / n:.3f}, zero={zero / n:.3f})")
        if r["sha256"] in hashes:
            fail(f"{acc}: duplicate sample content")
        hashes.add(r["sha256"])
        total_bytes += len(sample)
        total_values += n
        print(f"ok {acc} values={n} blocks={nblk} step={(lo + hi) / 2:.7g} k_max={kmax} "
              f"mode={mode_n / n:.4f} distinct={len(counts)}")

    ser = series[SERIES_ID]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest totals sample_count={ser['sample_count']} total_size_bytes={ser['total_size_bytes']} "
             f"vs realized {len(rows)} / {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB cap")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
