#!/usr/bin/env bash
# Independent verification: re-decodes every pinned evt1 file with a separate
# struct-based FITS reader (it does not import the build modules), recomputes
# the phas offset from the TFORMs, and checks samples, index, stats and
# manifest against it, under the same missing-value policy as build.sh.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="cxc_chandra_acis_evt1_faint_phas_island_i16"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=${DATASET_ID}"

python3 - "${SCRIPT_DIR}" "${DATA_DIR}" <<'PY'
from __future__ import annotations

from array import array
import csv
import gzip
import hashlib
import json
from pathlib import Path
import re
import statistics
import struct
import sys
import tomllib

recipe = Path(sys.argv[1])
data = Path(sys.argv[2]).resolve()
DATASET_ID = "cxc_chandra_acis_evt1_faint_phas_island_i16"
PRIMARY = "chandra_acis_evt1_faint_phas_3x3_i16"
downloads = data / "downloads" / DATASET_ID / "evt1"
samples_root = data / "samples" / DATASET_ID
index_path = data / "index" / DATASET_ID / "samples.jsonl"
stats_path = data / "filtered" / DATASET_ID / "file_stats.json"
WIDTH = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8, "C": 8, "M": 16}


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
                    v = v[1:].split("'")[0].rstrip() if v.startswith("'") else v.split("/")[0].strip()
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


manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
if manifest.get("dataset_id") != DATASET_ID:
    fail("manifest dataset_id mismatch")
declared = {s["id"]: s for s in manifest["series"]}
if set(declared) != {PRIMARY} or declared[PRIMARY]["role"] != "primary":
    fail(f"manifest series {sorted(declared)} unexpected")

with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as handle:
    sources = list(csv.DictReader(handle, delimiter="\t"))
names = [s["file_name"] for s in sources]
obsids = [int(s["obsid"]) for s in sources]
if not sources or len(set(names)) != len(names) or len(set(obsids)) != len(obsids):
    fail("sources.tsv must pin distinct files from distinct ObsIDs")
if obsids != sorted(obsids):
    fail("sources.tsv not ordered by obsid")

rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
by_path = {}
for row in rows:
    for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"):
        if key not in row:
            fail(f"index row missing {key}")
    if row["dataset_id"] != DATASET_ID or row["series_id"] != PRIMARY:
        fail(f"bad index identity {row['sample_path']}")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("int", 16, "little", 2):
        fail(f"bad numeric metadata {row['sample_path']}")
    if row["sample_path"] in by_path:
        fail(f"duplicate index path {row['sample_path']}")
    by_path[row["sample_path"]] = row
if len(rows) != len(sources):
    fail(f"index has {len(rows)} rows, expected {len(sources)}")

expected_paths, digests = set(), set()
total_events = 0
for src in sources:
    gz = (downloads / src["file_name"]).read_bytes()
    if len(gz) != int(src["size_bytes"]):
        fail(f"{src['file_name']}: size differs from pin")
    if src.get("sha256", "-").strip("-") and src["sha256"] != hashlib.sha256(gz).hexdigest():
        fail(f"{src['file_name']}: sha256 differs from pin")
    raw = gzip.decompress(gz)
    del gz
    found = [(c, off, n) for c, off, n in hdus(raw) if c.get("EXTNAME") == "EVENTS"]
    if len(found) != 1:
        fail(f"{src['file_name']}: expected one EVENTS HDU")
    cards, off, nbytes = found[0]
    for key, want in (("READMODE", "TIMED"), ("DATAMODE", "FAINT"), ("GRATING", "NONE"), ("INSTRUME", "ACIS"),
                      ("CONTENT", "EVT1"), ("SUM_2X2", "0"), ("CYCLE", "P"), ("DATACLAS", "OBSERVED")):
        if cards.get(key) != want:
            fail(f"{src['file_name']}: {key}={cards.get(key)!r}, want {want!r}")
    if cards.get("OBS_ID", "").strip() != src["obsid"] or cards.get("DATASUM") != src["datasum"]:
        fail(f"{src['file_name']}: OBS_ID/DATASUM differ from pin")
    # independent phas offset from the TFORM repeat counts and type widths
    width, po, pcol = 0, None, None
    for i in range(1, int(cards["TFIELDS"]) + 1):
        m = re.fullmatch(r"(\d*)([A-Z])", cards[f"TFORM{i}"].strip())
        rep = int(m.group(1) or 1)
        nb = -(-rep // 8) if m.group(2) == "X" else rep * WIDTH[m.group(2)]
        if cards.get(f"TTYPE{i}", "").strip().lower() == "phas":
            po, pcol = width, i
        width += nb
    if po is None or width != int(cards["NAXIS1"]):
        fail(f"{src['file_name']}: phas column missing or TFORMs do not add up to NAXIS1")
    if cards[f"TFORM{pcol}"].strip() != "9I" or cards.get(f"TDIM{pcol}", "").replace(" ", "") != "(3,3)":
        fail(f"{src['file_name']}: phas is not 9I (3,3)")
    n = int(cards["NAXIS2"])
    if n != int(src["naxis2"]) or nbytes != n * width:
        fail(f"{src['file_name']}: table geometry differs from pin")
    body = memoryview(raw)[off:off + nbytes]
    rowfmt = struct.Struct(f">{po}x9h{width - po - 18}x")
    flat = array("h")
    centre_max = 0
    for isl in rowfmt.iter_unpack(body):
        flat.extend(isl)
        if isl[4] >= max(isl):
            centre_max += 1
    del body, raw
    lo, hi = min(flat), max(flat)
    if lo < -4096 or hi > 4095:
        fail(f"{src['file_name']}: phas outside TLMIN/TLMAX (policy: fatal)")
    if lo == hi or len(set(flat)) < 50:
        fail(f"{src['file_name']}: degenerate phas")
    if centre_max / n < 0.95:
        fail(f"{src['file_name']}: centre pixel is the island maximum for only {centre_max / n:.4f}")
    total_events += n
    stem = src["file_name"].removesuffix(".fits.gz")
    rel = f"samples/{DATASET_ID}/{PRIMARY}/{stem}.bin"
    expected_paths.add(rel)
    row = by_path.get(rel)
    if row is None:
        fail(f"missing index row {rel}")
    stored = (data / rel).read_bytes()
    expect = array("h", flat)
    if sys.byteorder != "little":
        expect.byteswap()
    if stored != expect.tobytes():
        fail(f"{rel}: stored bytes differ from independent decode")
    if row["value_count"] != len(flat) or row["sample_size_bytes"] != len(stored) or row.get("shape") != [n, 9]:
        fail(f"{rel}: index counts/shape wrong")
    if row.get("min") != lo or row.get("max") != hi:
        fail(f"{rel}: index min/max differ from stored int16 values")
    if row.get("role") != "primary":
        fail(f"{rel}: index role differs from manifest")
    d = hashlib.sha256(stored).hexdigest()
    if d in digests:
        fail(f"{rel}: duplicate primary sample")
    digests.add(d)
    print(f"ok {src['file_name']}: events={n} range={lo}..{hi} centre_max={centre_max / n:.4f}")

if set(by_path) != expected_paths:
    fail("index lists samples not derived from sources.tsv")
on_disk = {p.relative_to(data).as_posix() for p in samples_root.rglob("*") if p.is_file()}
if on_disk != expected_paths:
    fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")

counts = [r["value_count"] for r in rows]
primary_bytes = sum(r["sample_size_bytes"] for r in rows)
if sum(counts) < 10_000 and primary_bytes < 102_400:
    fail("primary aggregate floor not met")
if statistics.median(counts) < 1_000:
    fail("median primary sample below 1,000 values")
if primary_bytes > 1_000_000_000:
    fail("primary output exceeds 1 GB")
spec = declared[PRIMARY]
if spec.get("sample_count") != len(rows) or spec.get("total_size_bytes") != primary_bytes:
    fail(f"manifest: {spec.get('sample_count')}/{spec.get('total_size_bytes')} != realized {len(rows)}/{primary_bytes}")

stats = json.loads(stats_path.read_text(encoding="utf-8"))
if (stats.get("primary_value_count"), stats.get("primary_sample_bytes"), stats.get("total_events")) != (
        sum(counts), primary_bytes, total_events):
    fail("build stats disagree with the independent decode")

print(f"verified files={len(sources)} events={total_events} primary_values={sum(counts)} "
      f"primary_bytes={primary_bytes} median_values={statistics.median(counts)}")
PY
echo "[$(date -u -Is)] verify complete"
