#!/usr/bin/env bash
# Independent verification: re-derives every vertex-X sample from the raw DSK
# files with scripts/verify_dsk.py (a separate struct-based DAS reader that
# does not import the build modules) and checks samples, index, stats and
# manifest against it.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="naif_dsk_spc_icq_small_body_shape_vertex_x_f64"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=${DATASET_ID}"

python3 -I -B - "${SCRIPT_DIR}" "${DATA_DIR}" <<'PY'
from __future__ import annotations

from array import array
import csv
import hashlib
import json
import math
import mmap
from pathlib import Path
import statistics
import struct
import sys
import tomllib

recipe = Path(sys.argv[1])
data = Path(sys.argv[2]).resolve()
sys.path.insert(0, str(recipe / "scripts"))
import verify_dsk  # noqa: E402  (independent reader; no das_dsk/dsk_check import)

if "das_dsk" in sys.modules or "dsk_check" in sys.modules:
    raise SystemExit("VERIFY FAILED: verify must not import the build reader")

DATASET_ID = "naif_dsk_spc_icq_small_body_shape_vertex_x_f64"
SERIES = "dsk_spc_icq_vertex_x_km_f64"
downloads = data / "downloads" / DATASET_ID
samples_root = data / "samples" / DATASET_ID
index_path = data / "index" / DATASET_ID / "samples.jsonl"
stats_path = data / "filtered" / DATASET_ID / "file_stats.json"


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
if manifest.get("dataset_id") != DATASET_ID:
    fail("manifest dataset_id mismatch")
declared = {s["id"]: s for s in manifest["series"]}
if set(declared) != {SERIES} or declared[SERIES]["role"] != "primary":
    fail(f"manifest series {sorted(declared)} unexpected")
spec = declared[SERIES]
if (spec["numeric_kind"], spec["bit_width"], spec["endianness"]) != ("float", 64, "little"):
    fail("manifest numeric metadata changed")

with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as handle:
    sources = list(csv.DictReader(handle, delimiter="\t", restval=""))
if len(sources) != 6 or len({r["file_name"] for r in sources}) != 6:
    fail("sources.tsv must pin 6 distinct files")
if {r["body"] for r in sources} != {"CERES", "VESTA", "ENCELADUS", "EROS", "PHOBOS"}:
    fail("unexpected body set")

recorded = {}
for line in (downloads / "checksums.sha256").read_text(encoding="utf-8").splitlines():
    digest, name = line.split(None, 1)
    recorded[name.strip()] = digest

rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
by_path = {}
for row in rows:
    for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"):
        if key not in row:
            fail(f"index row missing {key}: {row}")
    if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES:
        fail(f"bad index identity {row['sample_path']}")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("float", 64, "little", 8):
        fail(f"bad numeric metadata {row['sample_path']}")
    if row["sample_path"] in by_path:
        fail(f"duplicate index path {row['sample_path']}")
    by_path[row["sample_path"]] = row
if len(rows) != len(sources):
    fail(f"index has {len(rows)} rows, expected {len(sources)}")


def on_lattice(x: float) -> bool:
    d = float(f"{x:.5f}")
    return d == x or abs(d - x) <= 2.0 * math.ulp(x)


expected_paths = set()
digests = set()
by_body = {}
for src in sources:
    name = src["file_name"]
    q = int(src["q"])
    path = downloads / name
    if path.stat().st_size != int(src["size_bytes"]):
        fail(f"{name}: size differs from pin")
    with path.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as blob:
        digest = hashlib.sha256(blob).hexdigest()
        if recorded.get(name) != digest:
            fail(f"{name}: sha256 differs from download record")
        if src["sha256"].strip() != digest:
            fail(f"{name}: sha256 differs from pin")
        fmt = blob[84:92].decode("ascii")
        if fmt != src["binary_format"]:
            fail(f"{name}: format {fmt} != {src['binary_format']}")
        hdr, xs = verify_dsk.derive_x(blob)
    nv = hdr["nv"]
    if nv != 6 * (q + 1) ** 2 or hdr["np"] != 12 * q * q:
        fail(f"{name}: NV/NP {nv}/{hdr['np']} inconsistent with Q={q}")
    if hdr["data_type"] != 2.0 or int(hdr["center"]) != int(src["center_id"]):
        fail(f"{name}: DSK type/center mismatch")
    if min(xs) != hdr["bounds"][0] or max(xs) != hdr["bounds"][1]:
        fail(f"{name}: X min/max differ from segment vertex bounds")
    off = sum(1 for x in xs if not on_lattice(x))
    if off > 1e-4 * nv:
        fail(f"{name}: {off} of {nv} X values off the 1e-5 km lattice")
    f32 = sum(1 for x in xs if struct.unpack("<f", struct.pack("<f", x))[0] == x)
    if f32 > 0.01 * nv:
        fail(f"{name}: {f32} of {nv} X values float32-exact")
    if len(set(xs)) < 0.5 * nv:
        fail(f"{name}: X values degenerate (distinct {len(set(xs))} of {nv})")
    rel = f"samples/{DATASET_ID}/{SERIES}/{name[:-4]}.bin"
    expected_paths.add(rel)
    row = by_path.get(rel)
    if row is None:
        fail(f"missing index row {rel}")
    stored = (data / rel).read_bytes()
    if stored != struct.pack(f"<{nv}d", *xs):
        fail(f"{rel}: stored bytes differ from independent decode")
    values = struct.unpack(f"<{len(stored) // 8}d", stored)
    if row["value_count"] != nv or row["sample_size_bytes"] != 8 * nv or row.get("shape") != [nv]:
        fail(f"{rel}: index counts/shape wrong")
    if min(values) == max(values):
        fail(f"{rel}: constant sample")
    if row.get("min") != min(values) or row.get("max") != max(values):
        fail(f"{rel}: index min/max differ from stored doubles")
    if row.get("role") != "primary" or row.get("float_format") != "ieee754":
        fail(f"{rel}: index role/float_format wrong")
    if row.get("source_sha256") != digest or row.get("icq_q") != q or row.get("body") != src["body"]:
        fail(f"{rel}: index provenance wrong")
    sd = hashlib.sha256(stored).hexdigest()
    if sd in digests:
        fail(f"{rel}: duplicate sample")
    digests.add(sd)
    packed = array("d")
    packed.frombytes(stored)
    if sys.byteorder != "little":
        packed.byteswap()
    by_body.setdefault(src["body"], []).append((q, packed))
    del values, xs
    print(f"verified {rel} values={nv} off_lattice={off} f32_exact={f32}")

# Tiers of one body must be independent resamplings, not decimations of a finer
# tier (NAIF's coarser ICQ files of Ceres, Vesta Q<=512 and Enceladus are exact
# decimations and are therefore excluded; Eros 64q is excluded because a third of
# its X values equal the 512q grid values). Compare X on the coarse grid points.
for body, tiers in by_body.items():
    tiers.sort(key=lambda t: t[0])
    for a in range(len(tiers)):
        for b in range(a + 1, len(tiers)):
            (ql, xl), (qh, xh) = tiers[a], tiers[b]
            if qh % ql:
                continue
            r = qh // ql
            same = total = 0
            for f in range(6):
                for j in range(0, ql + 1, max(1, ql // 32)):
                    for i in range(ql + 1):
                        total += 1
                        same += xl[f * (ql + 1) ** 2 + j * (ql + 1) + i] == xh[f * (qh + 1) ** 2 + j * r * (qh + 1) + i * r]
            if same > 0.05 * total:
                fail(f"{body}: Q{ql} X is a decimation of Q{qh} ({same}/{total} grid points identical)")
            print(f"independence {body} Q{ql} vs Q{qh}: {same}/{total} coarse grid points identical")

if set(by_path) != expected_paths:
    fail("index lists samples not derived from sources.tsv")
on_disk = {p.relative_to(data).as_posix() for p in samples_root.rglob("*") if p.is_file()}
if on_disk != expected_paths:
    fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")

counts = [r["value_count"] for r in rows]
nbytes = sum(r["sample_size_bytes"] for r in rows)
if sum(counts) < 10_000 and nbytes < 102_400:
    fail("primary aggregate floor not met")
if statistics.median(counts) < 1_000:
    fail("median primary sample below 1,000 values")
if nbytes > 1_000_000_000:
    fail("primary output exceeds 1 GB")
if spec.get("sample_count") != len(rows) or spec.get("total_size_bytes") != nbytes:
    fail(f"manifest sample_count/total_size_bytes {spec.get('sample_count')}/{spec.get('total_size_bytes')} != realized {len(rows)}/{nbytes}")
stats = json.loads(stats_path.read_text(encoding="utf-8"))
if stats.get("primary_value_count") != sum(counts) or stats.get("primary_sample_bytes") != nbytes:
    fail("build stats disagree with the verified index")
print(f"verified files={len(rows)} primary_values={sum(counts)} primary_bytes={nbytes} median_values={statistics.median(counts)}")
PY
echo "[$(date -u -Is)] verify complete"
