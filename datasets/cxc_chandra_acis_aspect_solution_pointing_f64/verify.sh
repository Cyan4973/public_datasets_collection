#!/usr/bin/env bash
# Independent verification: re-decodes every pinned asol1 file with a separate
# struct-based FITS reader (it does not import the build modules) and checks
# samples, index, stats and manifest against it, under the same
# missing-value policy as build.sh.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="cxc_chandra_acis_aspect_solution_pointing_f64"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=${DATASET_ID}"

python3 - "${SCRIPT_DIR}" "${DATA_DIR}" <<'PY'
from __future__ import annotations

import csv
import gzip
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
DATASET_ID = "cxc_chandra_acis_aspect_solution_pointing_f64"
PRIMARY, TIME = "chandra_asol_mnc_ra_dec_roll_f64", "chandra_asol_time_f64"
downloads = data / "downloads" / DATASET_ID / "asol"
samples_root = data / "samples" / DATASET_ID
index_path = data / "index" / DATASET_ID / "samples.jsonl"
stats_path = data / "filtered" / DATASET_ID / "file_stats.json"
EXPECTED_FORMS = ["1D"] + ["1E"] * 12 + ["1D", "1D", "1D"] + ["1E"] * 3 + ["4D"]


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def hdus(raw: bytes):
    """Yield (cards, data_offset, data_bytes) for every HDU (independent reader)."""
    pos = 0
    while pos < len(raw) and raw[pos:pos + 8] in (b"SIMPLE  ", b"XTENSION"):
        cards = {}
        while True:
            block = raw[pos:pos + 2880]
            if len(block) < 2880:
                fail("truncated FITS header")
            pos += 2880
            done = False
            for k in range(36):
                c = block[80 * k:80 * k + 80].decode("ascii")
                if c.startswith("END") and not c[3:].strip():
                    done = True
                    break
                if c[8:10] == "= ":
                    v = c[10:].strip()
                    if v.startswith("'"):
                        v = v[1:].split("'")[0].rstrip()
                    else:
                        v = v.split("/")[0].strip()
                    cards.setdefault(c[:8].strip(), v)
            if done:
                break
        nbytes = 0
        if int(cards.get("NAXIS", 0)) > 0:
            nbytes = abs(int(cards["BITPIX"])) // 8
            for a in range(1, int(cards["NAXIS"]) + 1):
                nbytes *= int(cards[f"NAXIS{a}"])
            nbytes += int(cards.get("PCOUNT", 0))
        yield cards, pos, nbytes
        pos += -(-nbytes // 2880) * 2880


def angsep(ra1, de1, ra2, de2):
    r = math.radians
    s = math.sin(r(de1 - de2) / 2) ** 2 + math.cos(r(de1)) * math.cos(r(de2)) * math.sin(r(ra1 - ra2) / 2) ** 2
    return math.degrees(2 * math.asin(min(1.0, math.sqrt(s))))


manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
if manifest.get("dataset_id") != DATASET_ID:
    fail("manifest dataset_id mismatch")
declared = {s["id"]: s for s in manifest["series"]}
if set(declared) != {PRIMARY, TIME}:
    fail(f"manifest series {sorted(declared)} unexpected")
if declared[PRIMARY]["role"] != "primary" or declared[TIME]["role"] != "auxiliary":
    fail("manifest roles changed")

with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as handle:
    sources = list(csv.DictReader(handle, delimiter="\t"))
names = [s["file_name"] for s in sources]
if len(set(names)) != len(names) or not sources:
    fail("sources.tsv must pin distinct files")
obsids = [int(s["obsid"]) for s in sources]
if obsids != sorted(obsids):
    fail("sources.tsv not ordered by obsid")

rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
by_path = {}
for row in rows:
    for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"):
        if key not in row:
            fail(f"index row missing {key}")
    if row["dataset_id"] != DATASET_ID or row["series_id"] not in declared:
        fail(f"bad index identity {row['sample_path']}")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("float", 64, "little", 8):
        fail(f"bad numeric metadata {row['sample_path']}")
    if row["sample_path"] in by_path:
        fail(f"duplicate index path {row['sample_path']}")
    by_path[row["sample_path"]] = row
if len(rows) != 2 * len(sources):
    fail(f"index has {len(rows)} rows, expected {2 * len(sources)}")

expected_paths, digests = set(), set()
total_gaps = 0
for src in sources:
    gz = (downloads / src["file_name"]).read_bytes()
    if len(gz) != int(src["size_bytes"]):
        fail(f"{src['file_name']}: size differs from pin")
    sha = hashlib.sha256(gz).hexdigest()
    if src.get("sha256", "-").strip("-") and src["sha256"] != sha:
        fail(f"{src['file_name']}: sha256 differs from pin")
    raw = gzip.decompress(gz)
    found = [(c, off, n) for c, off, n in hdus(raw) if c.get("EXTNAME") == "ASPSOL"]
    if len(found) != 1:
        fail(f"{src['file_name']}: expected one ASPSOL HDU")
    cards, off, nbytes = found[0]
    if cards.get("NAXIS1") != "124" or int(cards["NAXIS2"]) != int(src["naxis2"]) or cards.get("TFIELDS") != "20":
        fail(f"{src['file_name']}: table geometry changed")
    forms = [cards.get(f"TFORM{i}") for i in range(1, 21)]
    if forms != EXPECTED_FORMS or [cards.get(f"TTYPE{i}") for i in (1, 14, 15, 16)] != ["time", "ra", "dec", "roll"]:
        fail(f"{src['file_name']}: column layout changed")
    if cards.get("OBS_ID", "").strip() != src["obsid"] or cards.get("GRATING") != "NONE":
        fail(f"{src['file_name']}: identity keywords changed")
    if not -200.0 <= float(cards["SIM_Z"]) <= -180.0 or float(cards["PITCHAMP"]) <= 1e-3 or float(cards["YAWAMP"]) <= 1e-3:
        fail(f"{src['file_name']}: not ACIS-S with dither on")
    n = int(cards["NAXIS2"])
    body = raw[off:off + nbytes]
    if len(body) != n * 124:
        fail(f"{src['file_name']}: truncated table")
    times = [struct.unpack_from(">d", body, 124 * i)[0] for i in range(n)]
    triples = [struct.unpack_from(">3d", body, 124 * i + 56) for i in range(n)]
    flat = [v for t in triples for v in t]
    if not all(math.isfinite(v) for v in times + flat):
        fail(f"{src['file_name']}: non-finite values (policy: fatal)")
    if any(b <= a for a, b in zip(times, times[1:])):
        fail(f"{src['file_name']}: times not strictly increasing")
    total_gaps += sum(1 for a, b in zip(times, times[1:]) if b - a > 1.5 * 0.25625)
    if not all(0 <= t[0] < 360 and -90 <= t[1] <= 90 and 0 <= t[2] < 360 for t in triples):
        fail(f"{src['file_name']}: angles out of domain")
    ra_nom, dec_nom = float(cards["RA_NOM"]), float(cards["DEC_NOM"])
    worst = max(angsep(t[0], t[1], ra_nom, dec_nom) for t in triples[:: max(1, n // 500)])
    if worst > 0.1:
        fail(f"{src['file_name']}: pointing {worst:.4f} deg from nominal")
    for axis in range(3):
        col = flat[axis::3]
        if min(col) == max(col):
            fail(f"{src['file_name']}: component {axis} constant")
    stem = src["file_name"].removesuffix(".fits.gz")
    for series, values, shape in ((PRIMARY, flat, [n, 3]), (TIME, times, [n])):
        rel = f"samples/{DATASET_ID}/{series}/{stem}.bin"
        expected_paths.add(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"missing index row {rel}")
        stored = (data / rel).read_bytes()
        if stored != struct.pack(f"<{len(values)}d", *values):
            fail(f"{rel}: stored bytes differ from independent decode")
        if row["value_count"] != len(values) or row["sample_size_bytes"] != len(stored) or row.get("shape") != shape:
            fail(f"{rel}: index counts/shape wrong")
        if min(values) == max(values):
            fail(f"{rel}: constant sample")
        if row.get("min") != min(values) or row.get("max") != max(values):
            fail(f"{rel}: index min/max differ")
        if row.get("role") != declared[series]["role"]:
            fail(f"{rel}: index role differs from manifest")
        if series == PRIMARY:
            d = hashlib.sha256(stored).hexdigest()
            if d in digests:
                fail(f"{rel}: duplicate primary sample")
            digests.add(d)

if set(by_path) != expected_paths:
    fail("index lists samples not derived from sources.tsv")
on_disk = {p.relative_to(data).as_posix() for p in samples_root.rglob("*") if p.is_file()}
if on_disk != expected_paths:
    fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")

primary_counts = [r["value_count"] for r in rows if r["series_id"] == PRIMARY]
primary_bytes = sum(r["sample_size_bytes"] for r in rows if r["series_id"] == PRIMARY)
if sum(primary_counts) < 10_000 and primary_bytes < 102_400:
    fail("primary aggregate floor not met")
if statistics.median(primary_counts) < 1_000:
    fail("median primary sample below 1,000 values")
if primary_bytes > 1_000_000_000:
    fail("primary output exceeds 1 GB")
for series, spec in declared.items():
    chosen = [r for r in rows if r["series_id"] == series]
    size = sum(r["sample_size_bytes"] for r in chosen)
    if spec.get("sample_count") != len(chosen) or spec.get("total_size_bytes") != size:
        fail(f"manifest {series}: {spec.get('sample_count')}/{spec.get('total_size_bytes')} != realized {len(chosen)}/{size}")

stats = json.loads(stats_path.read_text(encoding="utf-8"))
if (stats.get("primary_value_count"), stats.get("primary_sample_bytes"), stats.get("total_time_gaps")) != (
        sum(primary_counts), primary_bytes, total_gaps):
    fail("build stats disagree with the independent decode")

print(f"verified files={len(sources)} obsids={len(set(obsids))} primary_values={sum(primary_counts)} "
      f"primary_bytes={primary_bytes} median_values={statistics.median(primary_counts)} time_gaps={total_gaps}")
PY
echo "[$(date -u -Is)] verify complete"
