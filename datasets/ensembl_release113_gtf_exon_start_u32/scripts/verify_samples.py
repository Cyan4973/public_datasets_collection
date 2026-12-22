#!/usr/bin/env python3
"""Independently re-derive and check the exon-start samples.

Re-decodes every pinned GTF with a raw zlib stream decoder (multi-member gzip
aware, not the gzip module used by build), re-extracts column 4 of 'exon'
records with its own line/field splitting, and requires byte equality with
the stored sample.  Also checks the index (keys, sizes, sha256, min/max,
distinct count), that every pinned file is either a sample or a recorded
byte-identical drop, no orphan sample files, no duplicate samples, the same
fatal policy as build (start >= 1, start <= end < 2**32, strand +/-), the
manifest sample_count/total_size_bytes, the acceptance floors, and that the
streams are not constant/degenerate and use the 32-bit range.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tomllib
import zlib
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "ensembl_release113_gtf_exon_start_u32"
SERIES_ID = "exon_start_u32"
SUFFIX = ".113.chr.gtf.gz"
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def gz_lines(path: str, chunk: int = 1 << 22):
    """Yield lines (bytes, without newline) from a possibly multi-member gzip."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    tail = b""
    member_open = False  # True while a gzip member has started but not ended
    with open(path, "rb") as fh:
        while True:
            buf = fh.read(chunk)
            if not buf:
                break
            while buf:
                member_open = True
                data = d.decompress(buf)
                if data:
                    parts = (tail + data).split(b"\n")
                    tail = parts.pop()
                    yield from parts
                if d.eof:
                    member_open = False
                    buf = d.unused_data
                    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
                else:
                    buf = b""
    if member_open:
        raise SystemExit(f"{path}: truncated gzip stream")
    if tail:
        yield tail


def rederive(job: tuple[str, str]) -> dict:
    src, sample = job
    vals = array("I")
    for line in gz_lines(src):
        if not line or line[:1] == b"#":
            continue
        # columns: seqname source feature start end score strand frame attrs
        t1 = line.index(b"\t")
        t2 = line.index(b"\t", t1 + 1)
        t3 = line.index(b"\t", t2 + 1)
        if line[t2 + 1:t3] != b"exon":
            continue
        t4 = line.index(b"\t", t3 + 1)
        t5 = line.index(b"\t", t4 + 1)
        t6 = line.index(b"\t", t5 + 1)
        t7 = line.index(b"\t", t6 + 1)
        t8 = line.index(b"\t", t7 + 1)
        if line.find(b"\t", t8 + 1) != -1:
            raise SystemExit(f"{src}: exon line with more than 9 columns")
        start = int(line[t3 + 1:t4])
        end = int(line[t4 + 1:t5])
        if start < 1 or start > end or end > 0xFFFFFFFF:
            raise SystemExit(f"{src}: bad exon interval {start}..{end}")
        if line[t6 + 1:t7] not in (b"+", b"-"):
            raise SystemExit(f"{src}: bad exon strand")
        vals.append(start)
    stored = array("I")
    raw = Path(sample).read_bytes()
    stored.frombytes(raw)
    if sys.byteorder != "little":
        stored.byteswap()
    return {
        "sample": sample,
        "equal": stored == vals,
        "n": len(vals),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "min": min(stored) if stored else None,
        "max": max(stored) if stored else None,
        "distinct": len(set(stored)),
        "gt_u16": sum(1 for v in stored if v > 0xFFFF),
        "max_run": max_run(stored),
    }


def max_run(a: array) -> int:
    best = cur = 0
    prev = None
    for v in a:
        cur = cur + 1 if v == prev else 1
        prev = v
        if cur > best:
            best = cur
    return best


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--jobs", type=int, default=min(16, os.cpu_count() or 1))
    args = ap.parse_args()
    root = Path(args.data_root)
    recipe = Path(args.recipe_dir)
    errors: list[str] = []

    def fail(msg: str) -> None:
        errors.append(msg)
        print("FAIL", msg)

    pins = []
    for line in (recipe / "scripts" / "pins.tsv").read_text(encoding="ascii").splitlines():
        if line and not line.startswith("#"):
            d, f, size, _, _ = line.split("\t")
            pins.append((d, f, int(size)))
    if len(pins) != 118:
        fail(f"expected 118 pins, got {len(pins)}")

    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    dropped = {d["source_file"] for d in stats.get("dropped_identical", [])}

    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    by_src = {}
    for r in rows:
        miss = [k for k in INDEX_KEYS if k not in r]
        if miss:
            fail(f"index row missing {miss}")
            continue
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES_ID, "uint", 32, "little", 4):
            fail(f"index row metadata wrong: {r['sample_path']}")
        by_src[r["source_file"]] = r

    jobs = []
    for d, f, size in pins:
        src = root / "downloads" / DATASET_ID / "gtf" / f
        if not src.is_file() or src.stat().st_size != size:
            fail(f"download missing/wrong size: {f}")
            continue
        if f in dropped:
            if f in by_src:
                fail(f"{f} both dropped and indexed")
            continue
        r = by_src.get(f)
        if r is None:
            fail(f"pinned file {f} has no sample and is not a recorded drop")
            continue
        expect = f"samples/{DATASET_ID}/{SERIES_ID}/{f[: -len(SUFFIX)]}.u32"
        if r["sample_path"] != expect:
            fail(f"{f}: sample_path {r['sample_path']} != {expect}")
        jobs.append((str(src), str(root / r["sample_path"])))
    if set(by_src) - {f for _, f, _ in pins}:
        fail(f"index rows for unpinned files: {sorted(set(by_src) - {f for _, f, _ in pins})}")

    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.iterdir()}
    indexed = {Path(r["sample_path"]).name for r in rows}
    if on_disk != indexed:
        fail(f"orphan/missing sample files: extra={sorted(on_disk - indexed)[:5]} missing={sorted(indexed - on_disk)[:5]}")

    with ProcessPoolExecutor(args.jobs) as pool:
        results = list(pool.map(rederive, jobs))

    by_sample = {os.path.relpath(x["sample"], root): x for x in results}
    shas = set()
    total_gt = total_n = 0
    for r in rows:
        x = by_sample.get(r["sample_path"])
        if x is None:
            continue
        name = Path(r["sample_path"]).name
        if not x["equal"]:
            fail(f"{name}: stored values differ from re-derived exon starts")
        if x["n"] != r["value_count"] or 4 * x["n"] != r["sample_size_bytes"]:
            fail(f"{name}: value_count/size mismatch ({x['n']} vs {r['value_count']})")
        if x["sha256"] != r.get("sha256"):
            fail(f"{name}: sha256 mismatch")
        if x["sha256"] in shas:
            fail(f"{name}: duplicate sample bytes")
        shas.add(x["sha256"])
        if (x["min"], x["max"], x["distinct"]) != (r.get("min"), r.get("max"), r.get("distinct_values")):
            fail(f"{name}: min/max/distinct disagree with index")
        if x["n"] < 1000:
            fail(f"{name}: only {x['n']} values")
        if x["min"] < 1:
            fail(f"{name}: start < 1")
        if x["distinct"] < 0.05 * x["n"]:
            fail(f"{name}: degenerate stream (distinct {x['distinct']} of {x['n']})")
        if x["max_run"] > 1000:
            fail(f"{name}: run of {x['max_run']} identical values")
        total_gt += x["gt_u16"]
        total_n += x["n"]
        print(f"ok {name} n={x['n']} distinct={x['distinct']} max={x['max']} gt_u16={x['gt_u16'] / x['n']:.4f} max_run={x['max_run']}")

    if total_n and total_gt / total_n < 0.9:
        fail(f"only {total_gt / total_n:.3f} of values exceed 65535 (width honesty)")
    vc = sorted(r["value_count"] for r in rows)
    if len(vc) < 100:
        fail(f"only {len(vc)} samples")
    if vc and vc[len(vc) // 2] < 1000:
        fail("median sample below 1000 values")

    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")

    print(f"verify samples={len(rows)} values={total_n} bytes={total_bytes} median={vc[len(vc) // 2] if vc else 0} "
          f"frac_gt_u16={total_gt / max(total_n, 1):.4f} errors={len(errors)}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
