#!/usr/bin/env python3
"""Independent verification of the built ANYdrive joint-position samples.

Usage: verify.py <data_root> <recipe_dir>

Re-decodes every fetched member from the download ranges, re-derives the
float32 narrowing, re-applies the sample exclusion rules, and checks:
- the index covers exactly the members that pass the rules (no silent drops);
- each sample file is byte-identical to the re-derived float32 payload;
- every value is finite, on the f32(k * f32(2*pi/2^18)) tick lattice, and the
  sample is neither constant nor fill-like;
- index schema fields, and manifest sample_count / total_size_bytes.
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gt_zarr as gz  # noqa: E402
from validate_download import load_targets, range_path  # noqa: E402

DATASET_ID = "hf_grandtour_anymal_anydrive_joint_position_f32"
SERIES_ID = "anydrive_joint_position_f32"
MIN_VALUES = 1000
MAX_MODAL_FRACTION = 0.80
MIN_DISTINCT = 100
MIN_LATTICE_FRACTION = 0.999
TICK_F32 = struct.unpack("<f", struct.pack("<f", 2 * math.pi / 2 ** 18))[0]
REQUIRED = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rule_check(vals32: tuple, raw64_vals: tuple) -> str | None:
    n = len(vals32)
    if n < MIN_VALUES:
        return "below_min_values"
    if any(not math.isfinite(x) for x in raw64_vals):
        return "nonfinite_values"
    if any(a != b for a, b in zip(raw64_vals, vals32)):
        return "not_float32_exact"
    on = 0
    for x in vals32:
        k = round(x / TICK_F32)
        if struct.unpack("<f", struct.pack("<f", k * TICK_F32))[0] == x:
            on += 1
    if on / n < MIN_LATTICE_FRACTION:
        return "off_tick_lattice"
    cnt = Counter(vals32)
    if cnt.most_common(1)[0][1] / n >= MAX_MODAL_FRACTION:
        return "fill_like_modal_fraction"
    if len(cnt) < MIN_DISTINCT:
        return "degenerate_low_cardinality"
    return None


def main() -> None:
    data_root, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    ddir = data_root / "downloads" / DATASET_ID
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    by_path = {}
    for r in rows:
        missing = REQUIRED - r.keys()
        if missing:
            fail(f"index row lacks {sorted(missing)}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["float_format"]) != (
                DATASET_ID, SERIES_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"bad index schema in {r['sample_path']}")
        if r["sample_path"] in by_path:
            fail(f"duplicate sample {r['sample_path']}")
        by_path[r["sample_path"]] = r
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {str(p.relative_to(data_root)) for p in sample_dir.glob("*.bin")}
    if on_disk != set(by_path):
        fail(f"sample files and index differ: {sorted(on_disk ^ set(by_path))[:5]}")

    _missions, targets, _skipped = load_targets(recipe / "missions.tsv", ddir)
    expected = set()
    excluded = 0
    digests = set()
    for t in targets:
        frame = bytes(gz.parse_member_range(range_path(ddir, t).read_bytes(), t["chunk_member"]))
        n, chunk, _ = gz.check_zarray(t["zarray"])
        raw64, _ = gz.decode_f8_chunk(frame, n, chunk)
        v64 = struct.unpack(f"<{n}d", raw64)
        if any(not math.isfinite(x) for x in v64):
            excluded += 1
            continue
        raw32 = struct.pack(f"<{n}f", *v64)
        v32 = struct.unpack(f"<{n}f", raw32)
        why = rule_check(v32, v64)
        matches = [p for p in by_path if Path(p).name.startswith(f"{t['mission']}_{t['actuator']}_")]
        if why:
            excluded += 1
            if matches:
                fail(f"{matches[0]} should have been excluded ({why})")
            continue
        if len(matches) != 1:
            fail(f"{t['mission']} actuator {t['actuator']} passes the rules but has {len(matches)} samples")
        p = matches[0]
        expected.add(p)
        r = by_path[p]
        data = (data_root / p).read_bytes()
        if data != raw32:
            fail(f"{p} differs from the re-derived float32 payload")
        if len(data) != r["sample_size_bytes"] or n != r["value_count"]:
            fail(f"{p} size/value_count mismatch with index")
        if hashlib.sha256(data).hexdigest() != r["sha256"]:
            fail(f"{p} sha256 mismatch with index")
        if min(v32) == max(v32):
            fail(f"{p} is constant")
        if min(v32) != r["min"] or max(v32) != r["max"]:
            fail(f"{p} min/max mismatch with index")
        d = hashlib.sha256(data).digest()
        if d in digests:
            fail(f"{p} duplicates another sample byte-for-byte")
        digests.add(d)
    if expected != set(by_path):
        fail("index lists samples that do not correspond to a passing member")

    man = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one series")
    s = series[0]
    total = sum(r["sample_size_bytes"] for r in rows)
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    if total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    values = sorted(r["value_count"] for r in rows)
    median = values[len(values) // 2] if len(values) % 2 else (values[len(values) // 2 - 1] + values[len(values) // 2]) / 2
    if sum(values) < 10_000 or median < 1_000:
        fail("acceptance floor not met")
    print(f"verify_ok samples={len(rows)} excluded={excluded} missions={len({r['mission'] for r in rows})} "
          f"total_values={sum(values)} total_size_bytes={total} median_values={median}")


if __name__ == "__main__":
    main()
