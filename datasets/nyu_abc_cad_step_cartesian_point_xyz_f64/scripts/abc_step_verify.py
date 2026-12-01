#!/usr/bin/env python3
"""Independently re-derive and check the ABC STEP CARTESIAN_POINT samples.

This verifier does not import the builder. It re-streams the pinned archive,
splits each Part 21 DATA section into entity instances with a quote-aware
statement tokenizer, resolves the length-unit chain through an entity table,
converts REAL tokens through decimal.Decimal, re-applies the same population
rule (metre units, all points 3-D, >= 1,000 values, exact-duplicate removal,
200,000,000-byte cap in archive order), and requires byte-identical samples,
matching index rows, manifest totals, and non-degenerate content.
Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import subprocess
import sys
import tarfile
import tomllib
from collections import Counter
from decimal import Decimal
from pathlib import Path

DATASET_ID = "nyu_abc_cad_step_cartesian_point_xyz_f64"
SERIES_ID = "abc_0032_step_cartesian_point_xyz_f64"
MIN_VALUES = 1000
CAP_BYTES = 200_000_000
EXPECTED_STEP_MEMBERS = 10_000

STATEMENT = re.compile(r"#(\d+)\s*=\s*((?:[^;']++|'(?:[^']|'')*+')*+);")
SIMPLE = re.compile(r"([A-Z][A-Z0-9_]*)\s*\((.*)\)\s*$", re.DOTALL)
CP_ARGS = re.compile(r"\s*'(?:[^']|'')*'\s*,\s*\(([^()]*)\)\s*$")
REAL = re.compile(r"[-+]?[0-9]+\.[0-9]*(?:[eE][-+]?[0-9]+)?")


class Reject(Exception):
    pass


def squash(s: str) -> str:
    return "".join(s.split())


def si_metre(body: str) -> bool:
    b = squash(body)
    m = re.search(r"SI_UNIT\(([^,()]*),([^,()]*)\)", b)
    return "LENGTH_UNIT(" in b and m is not None and m.group(1) == "$" and m.group(2) == ".METRE."


def check_units(table: dict[str, str], unit_bodies: list[str]) -> None:
    if not unit_bodies:
        raise Reject("no length unit")
    for body in unit_bodies:
        b = squash(body)
        if "SI_UNIT(" in b:
            if not si_metre(b):
                raise Reject("SI length unit is not plain metre")
            continue
        m = re.search(r"CONVERSION_BASED_UNIT\('(.*?)',#(\d+)\)", b)
        if m is None or m.group(1).upper() != "METRE":
            raise Reject("conversion-based length unit is not METRE")
        factor = squash(table.get(m.group(2), ""))
        fm = re.match(r"LENGTH_MEASURE_WITH_UNIT\(LENGTH_MEASURE\(([^()]*)\),#(\d+)\)$", factor)
        if fm is None or Decimal(fm.group(1)) != 1:
            raise Reject("conversion factor is not 1")
        if not si_metre(table.get(fm.group(2), "")):
            raise Reject("conversion base is not SI metre")


def derive(raw: bytes) -> bytes:
    text = raw.decode("latin-1")
    if not text.lstrip().startswith("ISO-10303-21;"):
        raise Reject("not Part 21")
    text = "".join(text.splitlines())
    start = text.find("DATA;")
    if start < 0:
        raise Reject("no DATA section")
    end = text.find("ENDSEC;", start)
    if end < 0:
        raise Reject("unterminated DATA section")
    table: dict[str, str] = {}
    unit_bodies: list[str] = []
    coords: list[float] = []
    for m in STATEMENT.finditer(text, start + 5, end):
        ref, body = m.group(1), m.group(2).strip()
        if body.startswith("("):
            if "CARTESIAN_POINT" in body:
                raise Reject("CARTESIAN_POINT inside complex instance")
            if re.search(r"\bLENGTH_UNIT\s*\(", body):
                unit_bodies.append(body)
                table[ref] = body
            continue
        sm = SIMPLE.match(body)
        if sm is None:
            raise Reject("unparsed instance")
        name = sm.group(1)
        if name == "LENGTH_MEASURE_WITH_UNIT":
            table[ref] = body
        elif name == "CARTESIAN_POINT":
            am = CP_ARGS.match(sm.group(2))
            if am is None:
                raise Reject("CARTESIAN_POINT arguments")
            toks = [t.strip() for t in am.group(1).split(",")]
            if len(toks) != 3:
                raise Reject("CARTESIAN_POINT is not 3-D")
            for t in toks:
                if not REAL.fullmatch(t):
                    raise Reject("malformed REAL")
                coords.append(float(Decimal(t)))
        elif "CARTESIAN_POINT" in body:
            pass  # e.g. a name string; the entity itself is not a point
    check_units(table, unit_bodies)
    if not coords:
        raise Reject("no CARTESIAN_POINT")
    return struct.pack("<%dd" % len(coords), *coords)


def fail(msg: str) -> None:
    raise SystemExit("VERIFY FAIL: " + msg)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID

    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        fail("empty index")
    by_member = {r["source_member"]: r for r in rows}
    if len(by_member) != len(rows):
        fail("duplicate source_member in index")

    # 1. Re-derive the selection from the archive.
    proc = subprocess.Popen(["bsdtar", "-cf", "-", "--format", "pax", "@" + str(args.archive)], stdout=subprocess.PIPE)
    expected: list[tuple[str, str, int]] = []
    seen_sha: set[str] = set()
    total = 0
    n_members = 0
    stopped_at = None
    with tarfile.open(fileobj=proc.stdout, mode="r|") as tf:
        for member in tf:
            if not member.isfile():
                continue
            n_members += 1
            if stopped_at is not None:
                continue
            raw = tf.extractfile(member).read()
            try:
                payload = derive(raw)
            except Reject:
                continue
            if len(payload) // 8 < MIN_VALUES:
                continue
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen_sha:
                continue
            if total + len(payload) > CAP_BYTES:
                stopped_at = member.name
                continue
            seen_sha.add(digest)
            total += len(payload)
            expected.append((member.name, digest, len(payload)))
    proc.stdout.close()
    if proc.wait() != 0:
        fail("bsdtar failed")
    if n_members != EXPECTED_STEP_MEMBERS:
        fail(f"saw {n_members} archive members, expected {EXPECTED_STEP_MEMBERS}")

    # 2. Index rows must match the re-derived selection exactly, in order.
    if [e[0] for e in expected] != [r["source_member"] for r in rows]:
        fail(f"selection mismatch: re-derived {len(expected)} models, index has {len(rows)}")
    for (name, digest, size), row in zip(expected, rows):
        if row["sha256"] != digest or row["sample_size_bytes"] != size:
            fail(f"re-derived bytes differ for {name}")

    # 3. Sample files: bytes, index fields, stored-value statistics.
    total_values = 0
    worst_top_share = 0.0
    for row in rows:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                          ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8), ("float_format", "ieee754")):
            if row.get(key) != want:
                fail(f"{row['source_member']}: index {key}={row.get(key)!r}")
        path = root / row["sample_path"]
        data = path.read_bytes()
        if len(data) != row["sample_size_bytes"] or len(data) != 8 * row["value_count"]:
            fail(f"{path}: size mismatch")
        if row["value_count"] % 3 or row["point_count"] * 3 != row["value_count"]:
            fail(f"{path}: not whole xyz triples")
        if row["value_count"] < MIN_VALUES:
            fail(f"{path}: below {MIN_VALUES} values")
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            fail(f"{path}: sha256 mismatch")
        vals = struct.unpack("<%dd" % row["value_count"], data)
        if not all(math.isfinite(v) for v in vals):
            fail(f"{path}: non-finite value")
        lo, hi = min(vals), max(vals)
        if lo == hi:
            fail(f"{path}: constant sample")
        if lo != row["min"] or hi != row["max"]:
            fail(f"{path}: min/max mismatch")
        freq = Counter(vals)
        if len(freq) < 4:
            fail(f"{path}: degenerate (fewer than 4 distinct values)")
        top_share = freq.most_common(1)[0][1] / len(vals)
        if top_share > 0.9:
            fail(f"{path}: one value fills {top_share:.1%} of the sample")
        worst_top_share = max(worst_top_share, top_share)
        total_values += row["value_count"]
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory contains files not in the index (or is missing some)")

    # 4. Manifest and ingest statistics.
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(rows)}/{total}")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if stats["sample_count"] != len(rows) or stats["total_size_bytes"] != total or stats["cap_reached_at_member"] != stopped_at:
        fail("ingest_stats.json disagrees with the re-derived selection")
    if total > CAP_BYTES or total > 1_000_000_000:
        fail("primary bytes exceed cap")
    counts = sorted(r["value_count"] for r in rows)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if median < 1000:
        fail(f"median sample {median} values below floor")
    print(json.dumps({"verify": "ok", "samples": len(rows), "bytes": total, "values": total_values,
                      "median_values": median, "max_single_value_share": round(worst_top_share, 4),
                      "cap_reached_at": stopped_at}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
