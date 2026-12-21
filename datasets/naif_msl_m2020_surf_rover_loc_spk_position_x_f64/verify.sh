#!/usr/bin/env bash
# Independent verification: re-decodes every downloaded kernel with a
# separate struct-based DAF/SPK reader (it does not import the build modules)
# and checks samples, index, stats and manifest against it.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="naif_msl_m2020_surf_rover_loc_spk_position_x_f64"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=${DATASET_ID}"

python3 -I -B - "${SCRIPT_DIR}" "${DATA_DIR}" <<'PY'
from __future__ import annotations

import collections
import csv
import hashlib
import json
from pathlib import Path
import statistics
import struct
import sys
import tomllib

recipe = Path(sys.argv[1])
data = Path(sys.argv[2]).resolve()
DATASET_ID = "naif_msl_m2020_surf_rover_loc_spk_position_x_f64"
downloads = data / "downloads" / DATASET_ID
samples_root = data / "samples" / DATASET_ID
index_path = data / "index" / DATASET_ID / "samples.jsonl"
stats_path = data / "filtered" / DATASET_ID / "kernel_stats.json"
TARGET = {"msl": -76, "m2020": -168}
SERIES = {"msl": "msl_rover_position_x_f64", "m2020": "m2020_rover_position_x_f64"}
EXPECTED_KERNELS = {"msl": 26, "m2020": 17}
X_RANGE = {"msl": (-2495.0, -2480.0), "m2020": (690.0, 720.0)}  # realized: msl -2490.16..-2486.02, m2020 698.39..712.15


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
if manifest.get("dataset_id") != DATASET_ID:
    fail("manifest dataset_id mismatch")
declared = {s["id"]: s for s in manifest["series"]}
if set(declared) != set(SERIES.values()) or any(s.get("role") != "primary" for s in declared.values()):
    fail(f"manifest series {sorted(declared)} / roles unexpected")

with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as handle:
    sources = list(csv.DictReader(handle, delimiter="\t"))
counts = collections.Counter(r["rover"] for r in sources)
if dict(counts) != EXPECTED_KERNELS:
    fail(f"sources.tsv kernel counts {dict(counts)} != {EXPECTED_KERNELS}")
recorded = {}
for line in (downloads / "checksums.sha256").read_text().splitlines():
    digest, rel = line.split("  ", 1)
    recorded[rel] = digest


def decode(blob: bytes, rover: str) -> tuple[str, list[float], int, int]:
    """Independent DAF/SPK walk. Returns (format, x values in time order, rover segments, total segments)."""
    if len(blob) % 1024 or blob[:8] != b"DAF/SPK ":
        fail("not a whole DAF/SPK file")
    fmt = blob[88:96].decode("ascii")
    e = {"BIG-IEEE": ">", "LTL-IEEE": "<"}.get(fmt) or fail(f"format {fmt}")
    nd, ni = struct.unpack(e + "2i", blob[8:16])
    if (nd, ni) != (2, 6):
        fail("ND/NI")
    fward, bward = struct.unpack(e + "2i", blob[76:84])
    segs, rec, prev, total = [], fward, 0, 0
    while rec:
        base = (rec - 1) * 1024
        nxt, prv, nsum = (int(v) for v in struct.unpack(e + "3d", blob[base : base + 24]))
        if prv != prev:
            fail("summary chain PREV")
        for k in range(nsum):
            off = base + 24 + 40 * k
            b, en = struct.unpack(e + "2d", blob[off : off + 16])
            tgt, ctr, frm, typ, sw, ew = struct.unpack(e + "6i", blob[off + 16 : off + 40])
            total += 1
            if tgt == TARGET[rover]:
                if (ctr, frm, typ) != (499, 10014, 9):
                    fail(f"rover segment centre/frame/type {(ctr, frm, typ)}")
                segs.append((b, en, sw, ew))
        prev, rec = rec, nxt
    if prev != bward:
        fail("summary chain BWARD")
    segs.sort()
    xs: list[float] = []
    last_state = None
    for i, (b, en, sw, ew) in enumerate(segs):
        if i and b != segs[i - 1][1]:
            fail("rover segments do not abut")
        words = ew - sw + 1
        raw = blob[(sw - 1) * 8 : ew * 8]
        n = int(struct.unpack(e + "d", raw[-8:])[0])
        if 7 * n + (n - 1) // 100 + 2 != words:
            fail("type-9 length")
        st = struct.unpack(e + f"{6 * n}d", raw[: 48 * n])
        ep = struct.unpack(e + f"{n}d", raw[48 * n : 56 * n])
        if any(ep[j] < ep[j - 1] for j in range(1, n)):
            fail("epochs decrease")
        if not (ep[0] <= b and ep[-1] >= en):
            fail("coverage outside epochs")
        if any(st[j] != 0.0 for j in range(n * 6) if j % 6 >= 3):
            fail("non-zero velocity")
        if last_state is not None and tuple(st[:6]) != last_state:
            fail("abutting segments do not share boundary state")
        last_state = tuple(st[-6:])
        xs.extend(st[0::6])
    return fmt, xs, len(segs), total


index_rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
by_path = {r["sample_path"]: r for r in index_rows}
if len(by_path) != len(index_rows) or len(index_rows) != len(sources):
    fail(f"index has {len(index_rows)} rows for {len(sources)} kernels")
stats = {s["file_name"]: s for s in json.loads(stats_path.read_text())}
per_series = collections.defaultdict(list)
for row in sources:
    name, rover = row["file_name"], row["rover"]
    blob = (downloads / "kernels" / name).read_bytes()
    sha = hashlib.sha256(blob).hexdigest()
    if len(blob) != int(row["size_bytes"]) or recorded.get(f"kernels/{name}") != sha:
        fail(f"{name}: size or recorded sha256 mismatch")
    if row["sha256"] not in ("", "-") and row["sha256"] != sha:
        fail(f"{name}: pinned sha256 mismatch")
    if row["md5"] not in ("", "-") and hashlib.md5(blob).hexdigest() != row["md5"]:
        fail(f"{name}: PDS4 md5 mismatch")
    fmt, xs, nrov, nseg = decode(blob, rover)
    if (fmt, nrov, nseg, len(xs)) != (row["binary_format"], int(row["rover_segment_count"]), int(row["segment_count"]), int(row["n_total"])):
        fail(f"{name}: decoded (fmt, rover segs, segs, n)={(fmt, nrov, nseg, len(xs))} disagree with sources.tsv")
    lo, hi = X_RANGE[rover]
    if not all(lo < v < hi for v in xs):
        fail(f"{name}: x outside the {rover} site band")
    if len(set(xs)) < 100:
        fail(f"{name}: only {len(set(xs))} distinct x values (degenerate)")
    expected = struct.pack(f"<{len(xs)}d", *xs)
    series = SERIES[rover]
    rel = f"samples/{DATASET_ID}/{series}/{name[:-4]}.bin"
    sample = (data / rel).read_bytes()
    if sample != expected:
        fail(f"{rel}: bytes differ from the independent decode")
    r = by_path.get(rel) or fail(f"{rel} not indexed")
    want = {"dataset_id": DATASET_ID, "series_id": series, "numeric_kind": "float", "bit_width": 64,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(sample), "value_count": len(xs), "source_sha256": sha}
    for k, v in want.items():
        if r.get(k) != v:
            fail(f"{rel}: index {k}={r.get(k)!r} != {v!r}")
    if r["min"] != min(xs) or r["max"] != max(xs):
        fail(f"{rel}: index min/max mismatch")
    s = stats.get(name) or fail(f"{name} missing from kernel_stats.json")
    if s["n"] != len(xs) or s["distinct_x"] != len(set(xs)):
        fail(f"{name}: kernel_stats mismatch")
    per_series[series].append(xs)

on_disk = {str(p.relative_to(data)) for p in samples_root.rglob("*") if p.is_file()}
if on_disk != set(by_path):
    fail(f"stray or missing sample files: {sorted(on_disk ^ set(by_path))[:5]}")

total_values = 0
for series, samples in per_series.items():
    m = declared[series]
    count = len(samples)
    size = sum(8 * len(x) for x in samples)
    if (m["sample_count"], m["total_size_bytes"]) != (count, size):
        fail(f"{series}: manifest sample_count/total_size_bytes {(m['sample_count'], m['total_size_bytes'])} != realized {(count, size)}")
    med = statistics.median(len(x) for x in samples)
    if med < 1000:
        fail(f"{series}: median sample {med} values < 1000")
    values = [v for x in samples for v in x]
    if len(set(values)) < 1000:
        fail(f"{series}: degenerate ({len(set(values))} distinct values)")
    top = collections.Counter(values).most_common(1)[0][1] / len(values)
    note = " FILL-WARNING" if top >= 0.8 else ""
    total_values += len(values)
    print(f"series {series}: samples={count} values={len(values)} bytes={size} median={med} distinct={len(set(values))} top_value_fraction={top:.4f}{note}")
if total_values < 10000:
    fail(f"only {total_values} primary values")
print(f"verify ok: {len(sources)} kernels, {total_values} primary values, {8 * total_values} bytes")
PY
echo "[$(date -u -Is)] verify complete"
