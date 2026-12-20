#!/usr/bin/env python3
"""Independent verification of the Fish Tree of Life ATA branch-length samples.

Re-derives every value from the downloaded .xz with a different extraction
path than the builder (byte-level regex over the whole decompressed text
instead of a token state machine), then checks sample bytes, index rows,
hashes, degeneracy, and manifest totals.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "fishtreeoflife_ata_chronogram_branch_length_f64"
SERIES_ID = DATASET_ID
TREES = 100
TIPS = 31516
EDGES = 2 * TIPS - 2

LEN_RE = re.compile(rb":([^,();:]*)")
NUM_RE = re.compile(rb"[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?")
TIP_RE = re.compile(rb"[(,]([^(),:;]+):")
INTERNAL_LABEL_RE = re.compile(rb"\)[^:),;]")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    root = args.data_root

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series")
    ser = series[0]

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != TREES:
        fail(f"index has {len(rows)} rows, expected {TREES}")

    text = lzma.decompress(args.archive.read_bytes())
    trees = [t.strip() for t in text.split(b";")]
    if trees[-1] != b"":
        fail("archive does not end with ';'")
    trees = trees[:-1]
    if len(trees) != TREES:
        fail(f"archive has {len(trees)} trees, expected {TREES}")

    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected_names = [f"tree_{i:03d}.f64" for i in range(1, TREES + 1)]
    if on_disk != expected_names:
        fail(f"sample directory contents differ from expected {TREES} files")

    tipset_hash = None
    hashes = set()
    total_values = total_bytes = 0
    for i, (tree, row) in enumerate(zip(trees, rows), start=1):
        name = f"tree_{i:03d}.f64"
        if INTERNAL_LABEL_RE.search(tree):
            fail(f"{name}: internal node label present")
        if tree.count(b"(") != TIPS - 1 or tree.count(b")") != TIPS - 1 or tree.count(b",") != TIPS - 1:
            fail(f"{name}: not a fully bifurcating {TIPS}-tip tree")
        if not tree.endswith(b")"):
            fail(f"{name}: root has a branch length or label")
        tips = TIP_RE.findall(tree)
        if len(tips) != TIPS or len(set(tips)) != TIPS:
            fail(f"{name}: {len(tips)} tips ({len(set(tips))} unique), expected {TIPS}")
        th = hashlib.sha256(b"\n".join(sorted(tips))).hexdigest()
        if tipset_hash is None:
            tipset_hash = th
        elif th != tipset_hash:
            fail(f"{name}: tip set differs from tree_001")
        toks = LEN_RE.findall(tree)
        if len(toks) != EDGES:
            fail(f"{name}: {len(toks)} branch lengths, expected {EDGES}")
        vals = []
        for t in toks:
            if not NUM_RE.fullmatch(t):
                fail(f"{name}: malformed branch length {t!r}")
            v = float(t)
            if not math.isfinite(v) or v < 0:
                fail(f"{name}: invalid branch length {v}")
            vals.append(v)
        expected = struct.pack(f"<{EDGES}d", *vals)
        actual = (sample_dir / name).read_bytes()
        if actual != expected:
            fail(f"{name}: sample bytes differ from re-derived values")
        digest = hashlib.sha256(actual).hexdigest()
        if digest in hashes:
            fail(f"{name}: duplicate of an earlier tree")
        hashes.add(digest)
        distinct = len(set(vals))
        if distinct < EDGES // 2:
            fail(f"{name}: degenerate ({distinct} distinct values)")
        if min(vals) == max(vals):
            fail(f"{name}: constant series")
        want = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "float_format": "ieee754",
            "element_size_bytes": 8,
            "sample_size_bytes": len(actual),
            "value_count": EDGES,
            "tree_index": i,
            "tip_count": TIPS,
            "min": min(vals),
            "max": max(vals),
            "zero_count": sum(1 for v in vals if v == 0.0),
            "distinct_count": distinct,
            "sha256": digest,
        }
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{name}: index field {k}={row.get(k)!r}, expected {v!r}")
        total_values += EDGES
        total_bytes += len(actual)

    if ser["sample_count"] != TREES or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} != {TREES}/{total_bytes}")
    print(f"verify_ok trees={TREES} values={total_values} bytes={total_bytes} tipset_sha256={tipset_hash}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
