#!/usr/bin/env python3
"""Independent verifier for ncnr_ng7sans_ornl_detector_counts_i16.

Re-decodes every pinned raw file with its own code path (array module and
integer VAX F_floating math, no shared code with ng7sans_raw.py), re-applies
the pinned frame-selection rule, and checks that the emitted samples, the
index and the manifest agree exactly.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "ncnr_ng7sans_ornl_detector_counts_i16"
SERIES_ID = "ng7sans_ornl_detector_counts_i16"


def vax_float(b: bytes) -> float:
    """VAX F_floating via explicit bit math."""
    bits = (b[1] << 24) | (b[0] << 16) | (b[3] << 8) | b[2]
    sign = -1.0 if bits >> 31 else 1.0
    exp = (bits >> 23) & 0xFF
    if exp == 0:
        return 0.0
    frac = bits & 0x7FFFFF
    return sign * (0.5 + frac / float(1 << 24)) * 2.0 ** (exp - 128)


def rederive(buf: bytes) -> tuple[str, array]:
    if len(buf) != 33316:
        return "structure", array("h")
    words = array("h")
    words.frombytes(buf[514:])
    if sys.byteorder == "big":
        words.byteswap()
    assert len(words) == 16401
    markers = words[0::1022]
    pixels = array("h")
    for start in range(0, 16401, 1022):
        pixels.extend(words[start + 1 : start + 1022])
    if (
        buf[75:78] != b"RAW"
        or buf[214:219] != b"ORNL "
        or len(markers) != 17
        or any(markers)
        or len(pixels) != 16384
    ):
        return "structure", pixels
    if min(pixels) < 0:
        return "compressed_code", pixels
    total = sum(pixels)
    if abs(vax_float(buf[47:51]) - total) > 0.5 + total * 2.0**-22:
        return "detcnt_mismatch", pixels
    if vax_float(buf[368:372]) <= -5.0:
        return "beamstop_out", pixels
    if total < 16384:
        return "low_total", pixels
    if pixels.count(0) > 1638:
        return "sparse", pixels
    return "keep", pixels


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = Path(args.data_dir)
    if not root.is_absolute():
        root = Path(args.repo_root) / root
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest must declare exactly one primary series")
    series = series[0]

    lines = (recipe / "sources.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    sources = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line]
    raw_dir = root / "downloads" / DATASET_ID / "raw"

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l]
    by_path = {row["sample_path"]: row for row in index}
    if len(by_path) != len(index):
        raise SystemExit("duplicate sample_path in index")

    expected_paths = set()
    reasons: dict[str, int] = {}
    seen_digest: set[str] = set()
    for src in sources:
        name = f"{src['cycle']}__{src['experiment']}__{src['filename']}"
        buf = (raw_dir / name).read_bytes()
        if len(buf) != int(src["size_bytes"]) or hashlib.sha256(buf).hexdigest() != src["sha256"]:
            raise SystemExit(f"source integrity failure: {name}")
        decision, pixels = rederive(buf)
        if decision == "keep":
            le = array("h", pixels)
            if sys.byteorder == "big":
                le.byteswap()
            digest = hashlib.sha256(le.tobytes()).hexdigest()
            if digest in seen_digest:
                decision = "duplicate_content"
            seen_digest.add(digest)
        reasons[decision] = reasons.get(decision, 0) + 1
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
        if decision != "keep":
            if rel in by_path or (root / rel).exists():
                raise SystemExit(f"excluded frame was emitted: {name} ({decision})")
            continue
        expected_paths.add(rel)
        row = by_path.get(rel)
        if row is None:
            raise SystemExit(f"kept frame missing from index: {name}")
        data = (root / rel).read_bytes()
        stored = array("h")
        stored.frombytes(data)
        if sys.byteorder == "big":
            stored.byteswap()
        if stored != pixels:
            raise SystemExit(f"sample bytes differ from re-derived detector words: {name}")
        lo, hi = min(stored), max(stored)
        if lo == hi or len(set(stored)) < 3:
            raise SystemExit(f"degenerate sample: {name}")
        expect = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": 32768,
            "value_count": 16384,
            "min": lo,
            "max": hi,
            "source_sha256": src["sha256"],
            "sample_sha256": hashlib.sha256(data).hexdigest(),
        }
        for key, value in expect.items():
            if row.get(key) != value:
                raise SystemExit(f"index mismatch {name} {key}: {row.get(key)!r} != {value!r}")
        if len(data) != 32768 or lo < 0:
            raise SystemExit(f"bad sample size/range: {name}")

    if set(by_path) != expected_paths:
        raise SystemExit(f"index has {len(set(by_path) - expected_paths)} unexpected rows")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*")}
    if on_disk != expected_paths:
        raise SystemExit("sample directory contents differ from expected kept set")

    n = len(expected_paths)
    total_bytes = 32768 * n
    if series.get("sample_count") != n or series.get("total_size_bytes") != total_bytes:
        raise SystemExit(
            f"manifest scope mismatch: manifest sample_count={series.get('sample_count')} "
            f"total_size_bytes={series.get('total_size_bytes')} realized={n}/{total_bytes}"
        )
    if n < 1000:
        raise SystemExit(f"too few kept frames: {n}")
    experiments = {(r["cycle"], r["experiment"]) for r in index}
    cycles = {r["cycle"] for r in index}
    maxima = sorted(r["max"] for r in index)
    print(
        json.dumps(
            {
                "verify": "ok",
                "samples": n,
                "bytes": total_bytes,
                "decisions": dict(sorted(reasons.items())),
                "experiments": len(experiments),
                "cycles": len(cycles),
                "max_of_max": maxima[-1],
                "median_max": maxima[len(maxima) // 2],
            }
        )
    )


if __name__ == "__main__":
    main()
