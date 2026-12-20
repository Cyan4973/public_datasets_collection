#!/usr/bin/env python3
"""Build float64 branch-length samples from the Fish Tree of Life ATA chronograms.

Input: actinopt_full.trees.xz (100 ';'-terminated Newick trees, one per line).
Output: one raw little-endian float64 file per tree holding every branch length
in Newick (pre-order of ':' occurrence) order, plus a JSONL sample index and an
ingest statistics file.

The parser is a full Newick tokenizer: every character of every tree must
belong to a structural token ('(' ')' ','), a tip label, or a ':'-prefixed
branch length. Labels are never converted to numbers; only text after ':' is.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import lzma
import math
import re
import sys
from pathlib import Path

DATASET_ID = "fishtreeoflife_ata_chronogram_branch_length_f64"
SERIES_ID = "fishtreeoflife_ata_chronogram_branch_length_f64"
EXPECTED_TREES = 100
EXPECTED_TIPS = 31516
EXPECTED_LENGTHS = 2 * EXPECTED_TIPS - 2  # rooted, fully bifurcating, no root edge
ULTRAMETRIC_TOLERANCE_MYR = 1e-3

TOKEN_RE = re.compile(r"[(),]|:[^(),:;]*|[^(),:;]+")
LENGTH_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?")
LABEL_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.\-]*")


def iter_trees(path: Path):
    """Yield the text of each ';'-terminated tree, streamed from the .xz file."""
    buf = ""
    with lzma.open(path, "rt", encoding="ascii", newline="") as fh:
        while True:
            chunk = fh.read(1 << 22)
            if not chunk:
                break
            buf += chunk
            while True:
                idx = buf.find(";")
                if idx < 0:
                    break
                yield buf[:idx].strip()
                buf = buf[idx + 1:]
    if buf.strip():
        raise SystemExit(f"trailing non-tree text after last ';': {buf.strip()[:80]!r}")


def parse_tree(text: str, tree_no: int):
    """Return (lengths list[str], tip labels list[str], ultrametric spread)."""
    tokens = TOKEN_RE.findall(text)
    if sum(len(t) for t in tokens) != len(text):
        raise SystemExit(f"tree {tree_no}: tokenizer did not cover all characters")
    lengths: list[str] = []
    tips: list[str] = []
    depth = 0
    opens = closes = commas = 0
    prev = None  # previous structural kind: '(' ',' ')' 'label' 'len'
    for tok in tokens:
        c = tok[0]
        if c == "(":
            if prev not in (None, "(", ","):
                raise SystemExit(f"tree {tree_no}: '(' after {prev}")
            depth += 1
            opens += 1
            prev = "("
        elif c == ",":
            if prev != "len":
                raise SystemExit(f"tree {tree_no}: ',' after {prev} (missing branch length)")
            if depth < 1:
                raise SystemExit(f"tree {tree_no}: ',' at root level")
            commas += 1
            prev = ","
        elif c == ")":
            if prev != "len":
                raise SystemExit(f"tree {tree_no}: ')' after {prev} (missing branch length)")
            depth -= 1
            closes += 1
            if depth < 0:
                raise SystemExit(f"tree {tree_no}: unbalanced ')'")
            prev = ")"
        elif c == ":":
            if prev not in ("label", ")"):
                raise SystemExit(f"tree {tree_no}: ':' after {prev}")
            if prev == ")" and depth == 0:
                raise SystemExit(f"tree {tree_no}: unexpected root branch length")
            body = tok[1:]
            if not LENGTH_RE.fullmatch(body):
                raise SystemExit(f"tree {tree_no}: malformed branch length {body!r}")
            lengths.append(body)
            prev = "len"
        else:
            if prev not in ("(", ","):
                raise SystemExit(f"tree {tree_no}: label {tok!r} after {prev} (internal labels not expected)")
            if not LABEL_RE.fullmatch(tok):
                raise SystemExit(f"tree {tree_no}: unexpected tip label {tok!r}")
            tips.append(tok)
            prev = "label"
    if depth != 0 or prev != ")":
        raise SystemExit(f"tree {tree_no}: tree does not close at the root")
    if opens != closes or commas != opens or len(tips) != opens + 1:
        raise SystemExit(f"tree {tree_no}: not fully bifurcating (opens={opens} commas={commas} tips={len(tips)})")
    if len(tips) != EXPECTED_TIPS or len(lengths) != EXPECTED_LENGTHS:
        raise SystemExit(f"tree {tree_no}: tips={len(tips)} lengths={len(lengths)} expected {EXPECTED_TIPS}/{EXPECTED_LENGTHS}")
    if len(set(tips)) != len(tips):
        raise SystemExit(f"tree {tree_no}: duplicate tip labels")
    spread = ultrametric_spread(tokens, tree_no)
    return lengths, tips, spread


def ultrametric_spread(tokens: list[str], tree_no: int) -> tuple[float, float]:
    """Root-to-tip distance spread. Branch lengths follow their node, so walk
    the tokens in reverse: a length then applies to the subtree just closed."""
    # Reverse traversal: maintain stack of accumulated distance from root.
    stack = [0.0]
    pending = 0.0
    depths = []
    for tok in reversed(tokens):
        c = tok[0]
        if c == ":":
            pending = float(tok[1:])
        elif c == ")":
            stack.append(stack[-1] + pending)
            pending = 0.0
        elif c == "(":
            stack.pop()
        elif c == ",":
            pending = 0.0
        else:
            depths.append(stack[-1] + pending)
            pending = 0.0
    if len(stack) != 1:
        raise SystemExit(f"tree {tree_no}: depth replay unbalanced")
    return max(depths) - min(depths), max(depths)


def decimals_of(token: str) -> int:
    mant = token.split("e")[0].split("E")[0]
    return len(mant.split(".")[1]) if "." in mant else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--max-trees", type=int, default=0, help="self-test only: stop after N trees and skip the count check")
    args = ap.parse_args()

    data_root = args.data_root
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (sample_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.f64"):
        old.unlink()

    rows = []
    tree_stats = []
    reference_tips = None
    total_decimals = collections.Counter()
    n = 0
    for text in iter_trees(args.archive):
        n += 1
        if n > EXPECTED_TREES:
            raise SystemExit(f"more than {EXPECTED_TREES} trees in archive")
        lengths, tips, (spread, height) = parse_tree(text, n)
        tipset = sorted(tips)
        if reference_tips is None:
            reference_tips = tipset
        elif tipset != reference_tips:
            raise SystemExit(f"tree {n}: tip set differs from tree 1")
        if spread > ULTRAMETRIC_TOLERANCE_MYR:
            raise SystemExit(f"tree {n}: not ultrametric (root-to-tip spread {spread} Myr)")
        values = array.array("d", (float(t) for t in lengths))
        for v in values:
            if not math.isfinite(v) or v < 0.0:
                raise SystemExit(f"tree {n}: non-finite or negative branch length {v}")
        zero = sum(1 for v in values if v == 0.0)
        dec = collections.Counter(decimals_of(t) for t in lengths)
        total_decimals.update(dec)
        if sys.byteorder != "little":
            values.byteswap()
        payload = values.tobytes()
        if sys.byteorder != "little":
            values.byteswap()
        name = f"tree_{n:03d}.f64"
        (sample_dir / name).write_bytes(payload)
        vmin, vmax = min(values), max(values)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "float_format": "ieee754",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "tree_index": n,
            "tip_count": len(tips),
            "min": vmin,
            "max": vmax,
            "zero_count": zero,
            "distinct_count": len(set(values)),
            "root_to_tip_height_myr": height,
            "ultrametric_spread_myr": spread,
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        tree_stats.append({"tree_index": n, "height_myr": height, "spread_myr": spread,
                           "decimals_histogram": {str(k): v for k, v in sorted(dec.items())}})
        print(f"tree {n:03d}: values={len(values)} tips={len(tips)} min={vmin!r} max={vmax!r} "
              f"height={height:.6f} spread={spread:.3e} distinct={rows[-1]['distinct_count']}", flush=True)
        if args.max_trees and n >= args.max_trees:
            break

    if not args.max_trees and n != EXPECTED_TREES:
        raise SystemExit(f"expected {EXPECTED_TREES} trees, found {n}")
    tip_hash = hashlib.sha256("\n".join(reference_tips).encode()).hexdigest()
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    aggregate = hashlib.sha256("".join(r["sha256"] for r in rows).encode()).hexdigest()
    stats = {
        "dataset_id": DATASET_ID,
        "tree_count": n,
        "tip_count": EXPECTED_TIPS,
        "lengths_per_tree": EXPECTED_LENGTHS,
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "sorted_tip_label_sha256": tip_hash,
        "aggregate_sample_sha256": aggregate,
        "decimals_histogram_all_trees": {str(k): v for k, v in sorted(total_decimals.items())},
        "trees": tree_stats,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_ok trees={n} values={stats['total_values']} bytes={stats['total_bytes']} aggregate_sha256={aggregate}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
