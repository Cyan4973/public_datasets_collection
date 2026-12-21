#!/usr/bin/env python3
"""Independently re-derive every T4 sample and check index and manifest totals.

Usage: verify_samples.py <data_root> --manifest <manifest.toml>

Parsing here uses csv.DictReader and its own token rules (it does not call
common.parse_tick); only pinned constants are imported from common.py.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

DIGITS = re.compile(r"[0-9]+(\.0+)?")
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


BLOCK_FIELDS = ["anchor_ID_tag", "channel", "bitrate", "preamble", "prf", "txpower_tag"]


def rederive(path: Path) -> tuple[list[int], int, list[str]]:
    out: list[int] = []
    keys: list[str] = []
    rows = 0
    with path.open("r", encoding="ascii", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != C.EXPECTED_HEADER:
            fail(f"{path.name}: header differs")
        for rec in reader:
            rows += 1
            if None in rec or any(v is None for v in rec.values()):
                continue  # wrong field count -> dropped, same as build
            tok = rec["T4"].strip()
            if not DIGITS.fullmatch(tok):
                continue  # empty or non-integer -> dropped
            v = int(tok.split(".")[0])
            if v >= 1 << 40:
                fail(f"{path.name}: T4 {v} >= 2^40")
            out.append(v)
            keys.append("|".join(rec[f].strip() for f in BLOCK_FIELDS))
    return out, rows, keys


def block_stats(values: list[int], keys: list[str]) -> tuple[int, int, int]:
    """(in-block T4 decreases = wraps, boundary T4 decreases = reinits, blocks)."""
    starts = [0] + [i for i in range(1, len(keys)) if keys[i] != keys[i - 1]]
    start_set = set(starts)
    drops = [i for i in range(1, len(values)) if values[i] < values[i - 1]]
    reinits = sum(1 for i in drops if i in start_set)
    return len(drops) - reinits, reinits, len(starts) if values else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("data_root")
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    dsid = C.DATASET_ID
    manifest = tomllib.loads(Path(args.manifest).read_text())
    if manifest["dataset_id"] != dsid:
        fail("manifest dataset_id mismatch")
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != C.SERIES_ID:
        fail("expected exactly one primary series")
    series = prim[0]

    idx_path = root / "index" / dsid / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    if len(rows) != len(C.SHORT_FILES):
        fail(f"index has {len(rows)} rows, expected {len(C.SHORT_FILES)}")
    by_node = {r["tag_node"]: r for r in rows}
    ingest = json.loads((root / "filtered" / dsid / "ingest_stats.json").read_text())
    total_bytes = total_values = total_rows = 0
    hashes = set()
    lo, hi = C.SLOT_DELTA_BAND
    for name, (size, sha) in C.SHORT_FILES.items():
        node = int(C.node_of(name))
        src = root / "downloads" / dsid / name
        if not src.is_file() or src.stat().st_size != size:
            fail(f"{name}: missing or wrong size")
        if sha and hashlib.sha256(src.read_bytes()).hexdigest() != sha:
            fail(f"{name}: sha256 mismatch")
        values, nrows, keys = rederive(src)
        r = by_node.get(node)
        if r is None:
            fail(f"node {node} missing from index")
        for k in INDEX_KEYS:
            if k not in r:
                fail(f"index row node {node} lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (dsid, C.SERIES_ID, "uint", 64, "little", 8):
            fail(f"node {node}: index type fields wrong")
        expected_rel = f"samples/{dsid}/{C.SERIES_ID}/node_{node:02d}.bin"
        if r["sample_path"] != expected_rel:
            fail(f"node {node}: sample_path {r['sample_path']}")
        sample = root / r["sample_path"]
        raw = sample.read_bytes()
        expect = struct.pack(f"<{len(values)}Q", *values)
        if raw != expect:
            fail(f"node {node}: sample bytes differ from independent re-derivation")
        if len(raw) != r["sample_size_bytes"] or len(values) != r["value_count"]:
            fail(f"node {node}: size/count mismatch")
        dropped = nrows - len(values)
        if nrows != r["source_rows"] or dropped != r["dropped_rows"]:
            fail(f"node {node}: row accounting mismatch")
        if dropped > C.MAX_DROP_FRACTION * nrows:
            fail(f"node {node}: drop fraction too high")
        if len(values) < 1000:
            fail(f"node {node}: only {len(values)} values")
        distinct = len(set(values))
        if distinct < 0.5 * len(values) or distinct != r["distinct_values"]:
            fail(f"node {node}: degenerate or distinct mismatch ({distinct})")
        if min(values) != r["min"] or max(values) != r["max"]:
            fail(f"node {node}: min/max mismatch")
        deltas = [(b - a) % (1 << 40) for a, b in zip(values, values[1:])]
        band = sum(1 for d in deltas if lo <= d <= hi) / len(deltas)
        if band < C.MIN_SLOT_DELTA_FRACTION:
            fail(f"node {node}: only {band:.3f} of steps follow the slot schedule")
        mod512 = len({v % 512 for v in values})
        if mod512 < 400:
            fail(f"node {node}: T4 mod 512 not spread ({mod512} residues) - scheduled lattice?")
        wraps, reinits, blocks = block_stats(values, keys)
        if (wraps, reinits, blocks) != (r.get("counter_wraps"), r.get("counter_reinits"),
                                        r.get("config_blocks")):
            fail(f"node {node}: wraps/reinits/blocks {wraps}/{reinits}/{blocks} differ from index")
        fi = ingest["files"].get(name, {})
        if (wraps, reinits, blocks) != (fi.get("counter_wraps"), fi.get("counter_reinits"),
                                        fi.get("config_blocks")):
            fail(f"node {node}: wraps/reinits/blocks differ from ingest_stats.json")
        if blocks < 2 or reinits < 1:
            fail(f"node {node}: expected several configuration blocks with counter restarts")
        digest = hashlib.sha256(raw).hexdigest()
        if digest != r["sha256"] or digest in hashes:
            fail(f"node {node}: sha mismatch or duplicate payload")
        hashes.add(digest)
        total_bytes += len(raw)
        total_values += len(values)
        total_rows += nrows
        print(f"node {node:02d}: values={len(values)} dropped={dropped} distinct={distinct} "
              f"band={band:.4f} mod512_residues={mod512} wraps={wraps} reinits={reinits} "
              f"blocks={blocks} ok")

    if series["sample_count"] != len(rows):
        fail(f"manifest sample_count {series['sample_count']} != {len(rows)}")
    if series["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok: samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"source_rows={total_rows} dropped={total_rows - total_values}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
