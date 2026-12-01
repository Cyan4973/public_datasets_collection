#!/usr/bin/env python3
"""Build little-endian float64 CARTESIAN_POINT coordinate samples from the ABC
chunk 0032 STEP archive.

The 7z archive is never extracted to disk: `bsdtar -cf - --format pax @7z`
re-serializes its members as a tar stream on stdout, which is read here with
`tarfile` in streaming mode, in archive order (one sequential LZMA decode).

Selection, applied to models in archive order:
  1. the file is an ISO-10303-21 exchange structure with a DATA section;
  2. every LENGTH_UNIT is metre (SI METRE without prefix, or Onshape's
     CONVERSION_BASED_UNIT('METRE') whose factor is 1.0 SI METRE);
  3. every CARTESIAN_POINT token parses as a simple instance with exactly
     three REAL coordinates;
  4. the model has at least MIN_VALUES coordinate values;
  5. its stored float64 bytes are not an exact duplicate of an already kept
     model (SHA-256 of the sample bytes);
  6. collection stops at the first eligible model whose bytes would push the
     total above CAP_BYTES.
Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import tarfile
from pathlib import Path

DATASET_ID = "nyu_abc_cad_step_cartesian_point_xyz_f64"
SERIES_ID = "abc_0032_step_cartesian_point_xyz_f64"
MIN_VALUES = 1000
CAP_BYTES = 200_000_000
EXPECTED_STEP_MEMBERS = 10_000
MEMBER_RE = re.compile(r"^(\d{8})/(\d{8})_([0-9a-f]{24})_step_(\d{3})\.step$")

CP_TOKEN = re.compile(r"\bCARTESIAN_POINT\b")
CP_STMT = re.compile(
    r"#(\d+)\s*=\s*CARTESIAN_POINT\s*\(\s*'(?:[^']|'')*'\s*,\s*\(([^()]*)\)\s*\)\s*;"
)
STEP_REAL = re.compile(r"^[+-]?\d+\.\d*(?:[Ee][+-]?\d+)?$")
LENGTH_UNIT_TOKEN = re.compile(r"\bLENGTH_UNIT\s*\(")
LENGTH_UNIT_STMT = re.compile(r"#(\d+)\s*=\s*\(([^;]*?\bLENGTH_UNIT\b[^;]*)\)\s*;")


def statement(text: str, ref: str) -> str | None:
    m = re.search(r"(?:^|;)\s*#" + ref + r"\s*=\s*([^;]*);", text)
    return re.sub(r"\s+", "", m.group(1)) if m else None


def is_si_metre(body: str) -> bool:
    return "LENGTH_UNIT()" in body and "SI_UNIT($,.METRE.)" in body


def units_are_metre(text: str) -> tuple[bool, str]:
    units = LENGTH_UNIT_STMT.findall(text)
    if not units:
        return False, "no_length_unit"
    if len(units) != len(LENGTH_UNIT_TOKEN.findall(text)):
        return False, "length_unit_parse_mismatch"
    for _ref, raw in units:
        body = re.sub(r"\s+", "", raw)
        if "SI_UNIT(" in body:
            if not is_si_metre(body):
                return False, "si_length_unit_not_plain_metre"
            continue
        m = re.search(r"CONVERSION_BASED_UNIT\('([^']*)',#(\d+)\)", body)
        if not m or m.group(1).upper() != "METRE":
            return False, "conversion_unit_not_metre"
        factor = statement(text, m.group(2))
        fm = re.fullmatch(r"LENGTH_MEASURE_WITH_UNIT\(LENGTH_MEASURE\(([^()]*)\),#(\d+)\)", factor or "")
        if not fm or float(fm.group(1)) != 1.0:
            return False, "conversion_factor_not_one"
        base = statement(text, fm.group(2))
        if base is None or not is_si_metre(base):
            return False, "conversion_base_not_si_metre"
    return True, "ok"


def parse_model(raw: bytes) -> tuple[list[float] | None, str]:
    text = raw.decode("latin-1")
    if not text.lstrip().startswith("ISO-10303-21;"):
        return None, "not_iso_10303_21"
    text = text.replace("\r", "").replace("\n", "")  # Part 21: line breaks carry no meaning
    data_at = text.find("DATA;")
    if data_at < 0 or text.find("ENDSEC;", data_at) < 0:
        return None, "missing_data_section"
    ok, why = units_are_metre(text)
    if not ok:
        return None, why
    data = text[data_at:]
    matches = CP_STMT.findall(data)
    if len(matches) != len(CP_TOKEN.findall(data)):
        return None, "cartesian_point_parse_mismatch"
    values: list[float] = []
    for _ref, coords in matches:
        parts = [p.strip() for p in coords.split(",")]
        if len(parts) != 3:
            return None, "non_3d_cartesian_point"
        for p in parts:
            if not STEP_REAL.match(p):
                return None, "malformed_real"
            values.append(float(p))
    if not values:
        return None, "no_cartesian_points"
    return values, "ok"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()

    root = args.data_root
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    proc = subprocess.Popen(
        ["bsdtar", "-cf", "-", "--format", "pax", "@" + str(args.archive)],
        stdout=subprocess.PIPE,
    )
    reasons: dict[str, int] = {}
    rows: list[dict] = []
    kept_sha: dict[str, str] = {}
    duplicates: list[dict] = []
    total_bytes = 0
    member_index = -1
    cap_reached_at = None
    with tarfile.open(fileobj=proc.stdout, mode="r|") as tf:
        for member in tf:
            if not member.isfile():
                continue
            m = MEMBER_RE.match(member.name)
            if not m or m.group(1) != m.group(2):
                raise SystemExit(f"unexpected archive member {member.name!r}")
            member_index += 1
            if cap_reached_at is not None:
                reasons["beyond_cap"] = reasons.get("beyond_cap", 0) + 1
                continue
            raw = tf.extractfile(member).read()
            if len(raw) != member.size:
                raise SystemExit(f"short read for {member.name}")
            values, why = parse_model(raw)
            if values is None:
                reasons[why] = reasons.get(why, 0) + 1
                continue
            if len(values) < MIN_VALUES:
                reasons["below_min_values"] = reasons.get("below_min_values", 0) + 1
                continue
            payload = struct.pack(f"<{len(values)}d", *values)
            digest = hashlib.sha256(payload).hexdigest()
            if digest in kept_sha:
                reasons["exact_duplicate"] = reasons.get("exact_duplicate", 0) + 1
                duplicates.append({"member": member.name, "duplicate_of": kept_sha[digest]})
                continue
            if total_bytes + len(payload) > CAP_BYTES:
                cap_reached_at = member.name
                reasons["beyond_cap"] = reasons.get("beyond_cap", 0) + 1
                continue
            stored = struct.unpack(f"<{len(values)}d", payload)
            if not all(math.isfinite(v) for v in stored):
                raise SystemExit(f"non-finite coordinate in {member.name}")
            stem = Path(member.name).name[: -len(".step")]
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin"
            tmp = root / (rel + ".tmp")
            tmp.write_bytes(payload)
            os.replace(tmp, root / rel)
            kept_sha[digest] = member.name
            total_bytes += len(payload)
            rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(payload),
                    "value_count": len(values),
                    "point_count": len(values) // 3,
                    "abc_model_id": m.group(1),
                    "onshape_document_hash": m.group(3),
                    "onshape_part_index": int(m.group(4)),
                    "source_member": member.name,
                    "source_member_index": member_index,
                    "source_member_bytes": member.size,
                    "min": min(stored),
                    "max": max(stored),
                    "sha256": digest,
                }
            )
    proc.stdout.close()
    rc = proc.wait()
    if rc != 0:
        raise SystemExit(f"bsdtar exited with status {rc}")
    if member_index + 1 != EXPECTED_STEP_MEMBERS:
        raise SystemExit(f"expected {EXPECTED_STEP_MEMBERS} STEP members, saw {member_index + 1}")
    if not rows:
        raise SystemExit("no samples selected")

    with open(str(index_path) + ".tmp", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(str(index_path) + ".tmp", index_path)
    counts = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "archive": args.archive.name,
        "step_members_seen": member_index + 1,
        "min_values": MIN_VALUES,
        "cap_bytes": CAP_BYTES,
        "cap_reached_at_member": cap_reached_at,
        "sample_count": len(rows),
        "total_size_bytes": total_bytes,
        "total_values": sum(counts),
        "median_values": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "max_values": counts[-1],
        "min_values_kept": counts[0],
        "last_kept_member_index": rows[-1]["source_member_index"],
        "skip_reasons": dict(sorted(reasons.items())),
        "exact_duplicates": duplicates,
        "distinct_onshape_documents": len({r["onshape_document_hash"] for r in rows}),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "exact_duplicates"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
