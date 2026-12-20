#!/usr/bin/env bash
# Independent verification: re-decodes every downloaded kernel with a
# separate struct-based DAF/CK reader (it does not import the build modules)
# and checks samples, index, stats and manifest against it.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="naif_msl_m2020_rsm_mast_gimbal_quaternion_f64"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=${DATASET_ID}"

python3 - "${SCRIPT_DIR}" "${DATA_DIR}" <<'PY'
from __future__ import annotations

import collections
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import struct
import sys
import tomllib

recipe = Path(sys.argv[1])
data = Path(sys.argv[2]).resolve()
DATASET_ID = "naif_msl_m2020_rsm_mast_gimbal_quaternion_f64"
downloads = data / "downloads" / DATASET_ID
samples_root = data / "samples" / DATASET_ID
index_path = data / "index" / DATASET_ID / "samples.jsonl"
stats_path = data / "filtered" / DATASET_ID / "kernel_stats.json"
PAIRS = {
    ("msl", "azimuth"): (-76202, -76201, 3),
    ("msl", "elevation"): (-76204, -76203, 2),
    ("m2020", "azimuth"): (-168202, -168201, 3),
    ("m2020", "elevation"): (-168204, -168203, 2),
}


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
if manifest.get("dataset_id") != DATASET_ID:
    fail("manifest dataset_id mismatch")
declared = {s["id"]: s for s in manifest["series"]}
expected_series = {f"{r}_rsm_{g}_qw_f64" for r, g in PAIRS}
if set(declared) != expected_series or any(s.get("role") != "primary" for s in declared.values()):
    fail(f"manifest series {sorted(declared)} / roles unexpected")

with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as handle:
    sources = list(csv.DictReader(handle, delimiter="\t"))
rovers = collections.Counter(r["rover"] for r in sources)
if rovers != {"msl": 43, "m2020": 17} or len({r["file_name"] for r in sources}) != 60:
    fail(f"sources.tsv must pin 43 MSL + 17 M2020 distinct kernels, got {dict(rovers)}")
ranges = collections.Counter((r["rover"], r["sol_start"], r["sol_end"]) for r in sources)
if max(ranges.values()) != 1:
    fail("more than one version pinned for a sol range")

rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
by_path = {}
for row in rows:
    for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness", "element_size_bytes", "sample_size_bytes", "value_count"):
        if key not in row:
            fail(f"index row missing {key}: {row}")
    if row["dataset_id"] != DATASET_ID or row["series_id"] not in declared:
        fail(f"bad index identity {row['sample_path']}")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("float", 64, "little", 8):
        fail(f"bad numeric metadata {row['sample_path']}")
    if row["sample_path"] in by_path:
        fail(f"duplicate index path {row['sample_path']}")
    by_path[row["sample_path"]] = row
if len(rows) != 2 * len(sources):
    fail(f"index has {len(rows)} rows, expected {2 * len(sources)}")


def decode_q0(blob: bytes, rover: str, gimbal: str, name: str) -> list[float]:
    if blob[:8] != b"DAF/CK  " or len(blob) % 1024:
        fail(f"{name}: not a whole DAF/CK file")
    fmt = blob[88:96]
    e = {b"BIG-IEEE": ">", b"LTL-IEEE": "<"}.get(fmt)
    if e is None:
        fail(f"{name}: binary format {fmt!r}")
    nd, ni = struct.unpack_from(e + "ii", blob, 8)
    fward, bward, _free = struct.unpack_from(e + "iii", blob, 76)
    if (nd, ni) != (2, 6):
        fail(f"{name}: ND/NI {nd}/{ni}")
    descs = []
    rec, prev = fward, 0
    while rec:
        off = (rec - 1) * 1024
        nxt, prv, nsum = struct.unpack_from(e + "3d", blob, off)
        if int(prv) != prev:
            fail(f"{name}: broken summary chain")
        for i in range(int(nsum)):
            o = off + 24 + 40 * i
            b0, b1 = struct.unpack_from(e + "2d", blob, o)
            descs.append((b0, b1) + struct.unpack_from(e + "6i", blob, o + 16))
        prev, rec = rec, int(nxt)
    if prev != bward:
        fail(f"{name}: summary chain end {prev} != BWARD {bward}")
    inst, frame, axis = PAIRS[(rover, gimbal)]
    allowed = {PAIRS[(rover, "azimuth")][:2], PAIRS[(rover, "elevation")][:2]}
    for d in descs:
        if (d[2], d[3]) not in allowed or d[4] != 3 or d[5] != 1:
            fail(f"{name}: unexpected descriptor {d}")
    chosen = sorted((d for d in descs if d[2] == inst and d[3] == frame), key=lambda d: (d[0], d[1], d[6]))
    out = []
    for b0, b1, _i, _f, _t, _a, start, end in chosen:
        count = end - start + 1
        words = struct.unpack_from(f"{e}{count}d", blob, (start - 1) * 8)
        nints, n = int(words[-2]), int(words[-1])
        if count != 8 * n + (n - 1) // 100 + nints + (nints - 1) // 100 + 2:
            fail(f"{name}: segment length inconsistent with N={n} NINTS={nints}")
        epochs = words[7 * n : 8 * n]
        if any(b <= a for a, b in zip(epochs, epochs[1:])) or epochs[0] < b0 or epochs[-1] > b1:
            fail(f"{name}: epochs not increasing or outside coverage")
        for r in range(n):
            q = words[7 * r : 7 * r + 4]
            if any(q[c] != 0.0 for c in (1, 2, 3) if c != axis):
                fail(f"{name} {gimbal}: non-zero off-axis component at record {r}")
            if abs(math.sqrt(sum(c * c for c in q)) - 1.0) > 1e-9:
                fail(f"{name} {gimbal}: quaternion norm off at record {r}")
            out.append(q[0])
    if not out:
        fail(f"{name}: no {gimbal} records")
    return out


recorded = {}
for line in (downloads / "checksums.sha256").read_text(encoding="utf-8").splitlines():
    digest, rel = line.split(None, 1)
    recorded[rel.strip()] = digest

expected_paths = set()
digests = set()
fill_warnings = []
for src in sources:
    name, rover = src["file_name"], src["rover"]
    blob = (downloads / "kernels" / name).read_bytes()
    sha = hashlib.sha256(blob).hexdigest()
    if len(blob) != int(src["size_bytes"]) or recorded.get(f"kernels/{name}") != sha:
        fail(f"{name}: size or sha256 differs from pins/download record")
    if src["sha256"] not in ("", "-") and src["sha256"] != sha:
        fail(f"{name}: sha256 differs from sources.tsv pin")
    if src["md5"] not in ("", "-") and hashlib.md5(blob).hexdigest() != src["md5"]:
        fail(f"{name}: md5 differs from the PDS4 label pin")
    for gimbal in ("azimuth", "elevation"):
        series = f"{rover}_rsm_{gimbal}_qw_f64"
        q0 = decode_q0(blob, rover, gimbal, name)
        if len(q0) != int(src[f"{gimbal}_n"]):
            fail(f"{name} {gimbal}: {len(q0)} records, pinned {src[f'{gimbal}_n']}")
        rel = f"samples/{DATASET_ID}/{series}/{name[:-3]}.bin"
        expected_paths.add(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"missing index row {rel}")
        stored = (data / rel).read_bytes()
        if stored != struct.pack(f"<{len(q0)}d", *q0):
            fail(f"{rel}: stored bytes differ from independent decode")
        values = struct.unpack(f"<{len(stored) // 8}d", stored)
        if row["value_count"] != len(values) or row["sample_size_bytes"] != len(stored):
            fail(f"{rel}: index counts wrong")
        lo, hi = min(values), max(values)
        if lo == hi:
            fail(f"{rel}: constant sample")
        if lo < 0.0 or hi > 1.0:
            fail(f"{rel}: q0 outside [0, 1]")
        if row.get("min") != lo or row.get("max") != hi:
            fail(f"{rel}: index min/max differ from stored doubles")
        top = collections.Counter(values).most_common(1)[0][1] / len(values)
        if top >= 0.8:
            fill_warnings.append(f"{rel}: top value fraction {top:.3f}")
        digest = hashlib.sha256(stored).hexdigest()
        if digest in digests:
            fail(f"{rel}: duplicate sample payload")
        digests.add(digest)

if set(by_path) != expected_paths:
    fail("index lists samples not derived from sources.tsv")
on_disk = {p.relative_to(data).as_posix() for p in samples_root.rglob("*") if p.is_file()}
if on_disk != expected_paths:
    fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")

for series, spec in declared.items():
    chosen = [r for r in rows if r["series_id"] == series]
    size = sum(r["sample_size_bytes"] for r in chosen)
    if spec.get("sample_count") != len(chosen) or spec.get("total_size_bytes") != size:
        fail(f"manifest {series}: sample_count/total_size_bytes {spec.get('sample_count')}/{spec.get('total_size_bytes')} != realized {len(chosen)}/{size}")
    if statistics.median(r["value_count"] for r in chosen) < 1_000:
        print(f"note: {series} median sample below 1,000 values")
counts = [r["value_count"] for r in rows]
primary_bytes = sum(r["sample_size_bytes"] for r in rows)
if sum(counts) < 10_000 and primary_bytes < 102_400:
    fail("primary aggregate floor not met")
if statistics.median(counts) < 1_000:
    fail("median primary sample below 1,000 values")
if primary_bytes > 1_000_000_000:
    fail("primary output exceeds 1 GB")
stats = json.loads(stats_path.read_text(encoding="utf-8"))
if stats.get("primary_value_count") != sum(counts) or stats.get("primary_sample_bytes") != primary_bytes:
    fail("build stats disagree with the verified index")
for warning in fill_warnings:
    print(f"WARNING fill: {warning}")
print(f"verified kernels={len(sources)} primary_samples={len(rows)} primary_values={sum(counts)} primary_bytes={primary_bytes} median_values={statistics.median(counts)} fill_warnings={len(fill_warnings)}")
PY
echo "[$(date -u -Is)] verify complete"
