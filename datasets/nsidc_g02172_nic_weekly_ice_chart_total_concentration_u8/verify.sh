#!/usr/bin/env bash
# Independently re-check the built NIC total-concentration samples against the
# downloaded charts, the documented code table, the index and the manifest.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
LOG_FILE="$LOG_DIR/verify.$RUN_TS.log"
exec > >(tee "$LOG_FILE" "$LOG_DIR/verify.latest.log") 2>&1

echo "[$(date -Is)] verify start dataset=$DATASET_ID"

export DATA_ROOT DATASET_ID RECIPE_DIR
python3 -I - <<'PY'
from __future__ import annotations

import hashlib
import json
import os
import re
import statistics
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = "nic_total_ice_concentration_code_u8"
data_root = Path(os.environ["DATA_ROOT"])
recipe = Path(os.environ["RECIPE_DIR"])
N = 361 * 361
DOWNLOADED = 1706
EXPECTED = 1705  # one upstream byte-identical reissue dropped (2007-07-16 == 2007-07-02)
# Documented code set (G02172 user guide Table 1 plus spreadsheet code 255).
ALLOWED = set(range(0, 101, 5)) | {108, 157, 253, 254, 255}
ICE = set(range(0, 101, 5)) | {108}
NAME = re.compile(r"^nic_weekly_(\d{4})_(\d{2})_(\d{2})_tot_361x361\.bin$")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
if len(series) != 1 or series[0]["role"] != "primary":
    fail("manifest series missing")
ms = series[0]

src_sha = {}
sha_tsv = data_root / "downloads" / DATASET_ID / "charts_sha256.tsv"
for ln in sha_tsv.read_text(encoding="ascii").splitlines()[1:]:
    name, size, sha = ln.split("\t")
    src_sha[name] = (int(size), sha)
if len(src_sha) != DOWNLOADED:
    fail(f"download sha256 manifest has {len(src_sha)} rows")

index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
if len(rows) != EXPECTED:
    fail(f"index rows={len(rows)} expected {EXPECTED}")

agg = Counter()
digests = Counter()
dates = []
sizes = []
on_disk = {p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).iterdir()}
for r in rows:
    for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("role", "primary"),
                 ("numeric_kind", "uint"), ("bit_width", 8), ("endianness", "little"),
                 ("element_size_bytes", 1), ("sample_size_bytes", N), ("value_count", N),
                 ("natural_record_kind", ms["natural_record_kind"]),
                 ("source_format", ms["source_format"])):
        if r.get(k) != v:
            fail(f"{r.get('sample_path')}: {k}={r.get(k)!r} expected {v!r}")
    p = data_root / r["sample_path"]
    m = NAME.match(p.name)
    if not m:
        fail(f"bad sample name {p.name}")
    date = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    if r.get("chart_date") != date:
        fail(f"{p.name}: chart_date mismatch")
    dates.append(date)
    data = p.read_bytes()
    if len(data) != N:
        fail(f"{p.name}: {len(data)} bytes")
    src_name = p.name.replace("_tot_361x361.bin", "_tot.v0.bin")
    sha = hashlib.sha256(data).hexdigest()
    if src_sha.get(src_name) != (N, sha) or r.get("sha256") != sha:
        fail(f"{p.name}: not byte-identical to downloaded {src_name}")
    h = Counter(data)
    bad = set(h) - ALLOWED
    if bad:
        fail(f"{p.name}: undocumented codes {sorted(bad)}")
    if len(h) < 3 or len(set(h) & ICE) < 2:
        fail(f"{p.name}: degenerate code set {sorted(h)}")
    if {int(k): v for k, v in r["code_histogram"].items()} != dict(h):
        fail(f"{p.name}: histogram mismatch")
    if r.get("min") != min(data) or r.get("max") != max(data):
        fail(f"{p.name}: min/max mismatch")
    agg.update(h)
    digests[sha] += 1
    sizes.append(len(data))

if dates != sorted(dates) or len(set(dates)) != len(dates):
    fail("chart dates not strictly increasing")
if dates[0] != "1972-01-03" or dates[-1] != "2007-12-31":
    fail(f"date range {dates[0]}..{dates[-1]}")
if len(on_disk) != EXPECTED:
    fail(f"sample dir has {len(on_disk)} files")

total = sum(sizes)
dups = sum(c - 1 for c in digests.values() if c > 1)
if dups:
    fail(f"{dups} byte-identical duplicate charts in output")
# Every downloaded chart that is not a sample must be a byte-identical copy of
# an earlier-dated chart that is a sample.
sample_src = {r["sample_path"].rsplit("/", 1)[1].replace("_tot_361x361.bin", "_tot.v0.bin"): r["sha256"] for r in rows}
kept_sha = {}
for name, sha in sample_src.items():
    kept_sha.setdefault(sha, name)
dropped = sorted(set(src_sha) - set(sample_src))
if len(dropped) != DOWNLOADED - EXPECTED:
    fail(f"dropped charts {dropped}")
for name in dropped:
    orig = kept_sha.get(src_sha[name][1])
    if orig is None or not orig < name:
        fail(f"dropped chart {name} is not a reissue of an earlier kept chart")
if total < 100 * 1024 or statistics.median(sizes) < 1000 or total > 1_000_000_000:
    fail(f"floor/cap violated total={total}")
if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total:
    fail(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} != {len(rows)}/{total}")
top = max(agg.values()) / total
if top >= 0.8:
    fail(f"one code fills {top:.3f} of all cells")

stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
if {int(k): v for k, v in stats["code_histogram"].items()} != dict(agg) or stats["primary_values"] != total:
    fail("ingest_stats mismatch")

print(f"verified samples={len(rows)} bytes={total} codes={sorted(agg)} duplicates={dups} top_code_share={top:.3f}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
