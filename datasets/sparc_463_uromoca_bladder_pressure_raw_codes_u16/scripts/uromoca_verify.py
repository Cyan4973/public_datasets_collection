"""Independently re-derive and check the SPARC 463 UroMOCA uint16 samples.

Uses a separate byte-level line splitter (no csv module) and a struct-based
decoder of the written samples. Re-applies the same missing-value and drop
policy (trim leading/trailing 0 runs, keep interior 0 dropouts, drop < 1000
values, drop modal value >= 80%) and compares every sample byte-for-byte plus
every index field, then checks manifest totals and degeneracy guards.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import uromoca_common as C  # noqa: E402

MIN_DISTINCT = 32
MIN_CHANGE_FRACTION = 0.02


def fail(msg: str) -> None:
    raise SystemExit("VERIFY FAILED: " + msg)


def rederive(path: str, layout: str) -> tuple[list[int], int]:
    with open(path, "rb") as handle:
        lines = handle.read().split(b"\n")
    lines = [ln[:-1] if ln.endswith(b"\r") else ln for ln in lines]
    if layout == "headerless_uromoca5_2022":
        col, width, body = 1, 5, lines
    else:
        header = lines[0].decode("latin-1").split(",")
        matches = [i for i, name in enumerate(header) if name == C.PRESSURE_HEADER]
        if len(matches) != 1:
            fail(f"{path}: header lacks a unique {C.PRESSURE_HEADER!r}")
        col, width, body = matches[0], len(header), lines[1:]
    out = []
    malformed = 0
    ident = ident_n = 0
    for ln in body:
        if not ln.strip(b" ,\t"):
            continue
        fields = ln.split(b",")
        cell = fields[col].strip() if len(fields) == width else b""
        if len(fields) != width or not cell.isdigit():
            malformed += 1
            continue
        v = int(cell)
        if v > 65535:
            fail(f"{path}: value {v} > 65535")
        out.append(v)
        if layout == "headerless_uromoca5_2022":
            ident_n += 1
            try:
                if abs(float(fields[2]) - (0.05 * v - 800.0)) < 0.01:
                    ident += 1
            except ValueError:
                pass
    if malformed > C.MAX_MALFORMED_ROWS_PER_FILE:
        fail(f"{path}: {malformed} malformed rows")
    if layout == "headerless_uromoca5_2022" and (ident_n == 0 or ident / ident_n < C.HEADERLESS_MIN_IDENTITY_FRACTION):
        fail(f"{path}: headerless calibration identity proof fails")
    return out, malformed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()
    root = args.data_root
    with open(args.manifest, "rb") as handle:
        manifest = tomllib.load(handle)
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primaries) != 1 or primaries[0]["id"] != C.SERIES_ID:
        fail("manifest must declare exactly one primary series " + C.SERIES_ID)
    series = primaries[0]

    index_path = os.path.join(root, "index", C.DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as handle:
        index = [json.loads(line) for line in handle if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")

    expected_paths = []
    hashes = set()
    total_bytes = 0
    total_values = 0
    excluded = {r["key"] for r in C.read_inventory(include_excluded=True) if not r["included"]}
    for row in C.read_inventory():
        path = os.path.join(root, "downloads", C.DATASET_ID, "primary", row["key"])
        values, malformed = rederive(path, row["layout"])
        lead = 0
        while lead < len(values) and values[lead] == 0:
            lead += 1
        trail = 0
        while trail < len(values) - lead and values[len(values) - 1 - trail] == 0:
            trail += 1
        kept = values[lead:len(values) - trail]
        if len(kept) < C.MIN_VALUES:
            continue
        freq: dict[int, int] = {}
        for v in kept:
            freq[v] = freq.get(v, 0) + 1
        modal_n = max(freq.values())
        if modal_n / len(kept) >= C.MAX_MODAL_FRACTION:
            continue
        rel = os.path.join("samples", C.DATASET_ID, C.SERIES_ID, C.sample_name(row["key"]))
        expected_paths.append(rel)
        rec = by_path.get(rel)
        if rec is None:
            fail(f"index lacks expected sample {rel}")
        with open(os.path.join(root, rel), "rb") as handle:
            blob = handle.read()
        if len(blob) % 2:
            fail(f"{rel}: odd byte length")
        stored = list(struct.unpack(f"<{len(blob) // 2}H", blob))
        if stored != kept:
            fail(f"{rel}: stored values differ from re-derived CSV column")
        if stored[0] == 0 or stored[-1] == 0:
            fail(f"{rel}: leading/trailing zero not trimmed")
        distinct = len(set(stored))
        changes = sum(1 for a, b in zip(stored, stored[1:]) if a != b) / (len(stored) - 1)
        if distinct < MIN_DISTINCT or changes < MIN_CHANGE_FRACTION:
            fail(f"{rel}: degenerate (distinct={distinct}, change_fraction={changes:.4f})")
        digest = hashlib.sha256(blob).hexdigest()
        if digest in hashes:
            fail(f"{rel}: duplicate sample payload")
        hashes.add(digest)
        checks = {
            "dataset_id": C.DATASET_ID, "series_id": C.SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(blob),
            "value_count": len(stored), "sha256": digest, "leading_zeros_trimmed": lead,
            "trailing_zeros_trimmed": trail, "interior_zero_count": stored.count(0),
            "min": min(stored), "max": max(stored), "distinct_values": distinct,
            "malformed_rows_dropped": malformed, "rows_parsed": len(values),
            "source_key": "463/files/primary/" + row["key"],
        }
        for k, v in checks.items():
            if rec.get(k) != v:
                fail(f"{rel}: index field {k}={rec.get(k)!r} != {v!r}")
        if row["key"] in excluded:
            fail(f"{rel}: excluded file emitted")
        total_bytes += len(blob)
        total_values += len(stored)

    if sorted(expected_paths) != sorted(by_path):
        fail(f"index sample set differs from re-derived set: extra={sorted(set(by_path) - set(expected_paths))}")
    on_disk = sorted(os.listdir(os.path.join(root, "samples", C.DATASET_ID, C.SERIES_ID)))
    if on_disk != sorted(os.path.basename(p) for p in expected_paths):
        fail("sample directory contains unexpected files")
    if series["sample_count"] != len(expected_paths):
        fail(f"manifest sample_count {series['sample_count']} != realized {len(expected_paths)}")
    if series["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != realized {total_bytes}")
    sizes = sorted(r["value_count"] for r in index)
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if total_values < 10000 or median < 1000:
        fail(f"below floor: values={total_values}, median={median}")
    print(f"verify ok: {len(expected_paths)} samples, {total_values} values, {total_bytes} bytes, median {median} values")
    return 0


if __name__ == "__main__":
    sys.exit(main())
