#!/usr/bin/env bash
# Independent verification (local files only): re-check the rights evidence
# and the pinned plan, re-decode every source COG with the separate decoder
# scripts/cdist_independent_decode.py, byte-compare it with the built sample,
# recompute every statistic with different code paths (array.count, raw
# high-byte counts, map/operator.sub neighbour differences), compare them with
# the index, re-apply the shared bounds, and check the manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_landsat_c2_l2sp_st_cdist_cloud_distance_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1 DATA_ROOT RECIPE_DIR

python3 "$RECIPE_DIR/scripts/cdist_cog.py" selftest

python3 - <<'PY'
from __future__ import annotations

import array
import base64
import csv
import hashlib
import json
import math
import operator
import os
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

recipe_dir = Path(os.environ["RECIPE_DIR"])
data_root = Path(os.environ["DATA_ROOT"])
sys.path.insert(0, str(recipe_dir / "scripts"))
import cdist_bounds as B  # noqa: E402
import cdist_independent_decode as ind  # noqa: E402
import plan_check  # noqa: E402

download_dir = data_root / "downloads" / B.DATASET_ID
index_path = data_root / "index" / B.DATASET_ID / "samples.jsonl"
problems: list[str] = []


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


# Rights evidence, re-checked offline.
with (download_dir / "rights_receipts.tsv").open(encoding="utf-8", newline="") as fh:
    rights = list(csv.DictReader(fh, delimiter="\t"))
for r in rights:
    saved = download_dir / "rights" / r["file"]
    if hashlib.sha256(saved.read_bytes()).hexdigest() != r["sha256"]:
        fail(f"rights file {r['file']} changed")
    res = subprocess.run([sys.executable, str(recipe_dir / "scripts" / "rights_check.py"), r["kind"], str(saved)],
                         capture_output=True, text=True)
    if res.returncode != 0:
        fail(f"rights check {r['kind']} failed: {res.stderr.strip()}")
    print(f"rights ok kind={r['kind']} file={r['file']}")
kinds = {r["kind"] for r in rights}
if "mpc" not in kinds or not kinds & {"usgs", "aws"}:
    fail(f"rights kinds {sorted(kinds)}")

plan = plan_check.load(str(recipe_dir / "sources.tsv"))
plan_check.check(plan, B.EXPECTED_SCENES, B.EXPECTED_DOWNLOAD_BYTES)
by_item = {r["item_id"]: r for r in plan}

rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
if len(rows) != B.EXPECTED_SCENES or {r["stac_item_id"] for r in rows} != set(by_item):
    fail(f"index has {len(rows)} rows / items differ from the plan")

total_values = total_bytes = total_gt255 = 0
for row in rows:
    p = by_item[row["stac_item_id"]]
    src = download_dir / "scenes" / p["url"].rsplit("/", 1)[1]
    blob = src.read_bytes()
    if len(blob) != int(p["size_bytes"]) or base64.b64encode(hashlib.md5(blob).digest()).decode() != p["content_md5_b64"]:
        fail(f"{src.name}: size/MD5 differ from the pinned plan")
    if hashlib.sha256(blob).hexdigest() != row["source_sha256"]:
        fail(f"{src.name}: sha256 differs from index")
    del blob
    (h, w), raster = ind.decode_file(str(src))
    if [h, w] != row["sample_shape"] or (h, w) != (int(p["proj_rows"]), int(p["proj_cols"])):
        fail(f"{src.name}: shape {h}x{w} vs index {row['sample_shape']} / plan")
    sample = data_root / row["sample_path"]
    built = sample.read_bytes()
    if built != raster:
        fail(f"{sample.name}: built bytes differ from the independent decode")
    if hashlib.sha256(built).hexdigest() != row["sha256"]:
        fail(f"{sample.name}: sha256 differs from index")
    del built
    n = h * w
    if row["value_count"] != n or row["sample_size_bytes"] != 2 * n or len(raster) != 2 * n:
        fail(f"{sample.name}: value_count/size mismatch")
    for key, want in (("numeric_kind", "int"), ("bit_width", 16), ("endianness", "little"),
                      ("element_size_bytes", 2), ("series_id", B.SERIES_ID), ("dataset_id", B.DATASET_ID),
                      ("natural_record_kind", B.NATURAL_RECORD_KIND), ("source_format", B.SOURCE_FORMAT),
                      ("source_field", B.SOURCE_FIELD)):
        if row.get(key) != want:
            fail(f"{sample.name}: index {key}={row.get(key)!r} != {want!r}")
    arr = array.array("h")
    arr.frombytes(raster)
    if sys.byteorder != "little":
        arr.byteswap()
    fill = arr.count(B.FILL)
    zero = arr.count(0)
    hb = raster[1::2]
    # high byte 0x00 -> 0..255; 0xD8 occurs only for the fill (-9999 = 0xD8F1) since
    # valid distances are non-negative; 0x80..0xFF otherwise would be negative.
    negative = sum(hb.count(bytes([b])) for b in range(0x80, 0x100)) - fill
    gt255 = n - hb.count(0) - fill - negative
    distinct = set(arr)
    distinct.discard(B.FILL)
    vmax, vmin = max(distinct), min(distinct)
    top_value, top_count = Counter(arr).most_common(1)[0]
    valid = n - fill

    def bad_pairs(a_seq, b_seq) -> tuple[int, int]:
        """(valid pairs with |a-b| > step, max |a-b| over valid pairs) via difference histograms.

        Valid values are >= 0 and fill is -9999, so a valid/fill pair has |d| >= 9999 and a
        fill/fill pair has d == 0; valid/valid pairs have |d| <= 32767 - 0 but in practice
        < 9999 (distances under 100 km). Pairs with |d| >= 9999 are excluded; this is exact
        while valid_max < 9999, which is asserted below.
        """
        diffs = Counter(map(operator.sub, a_seq, b_seq))
        bad = sum(c for d, c in diffs.items() if B.LIPSCHITZ_STEP < abs(d) < 9999)
        dmax = max((abs(d) for d in diffs if abs(d) < 9999), default=0)
        return bad, dmax

    if vmax >= 9999:
        fail(f"{sample.name}: valid max {vmax} >= 9999 breaks the verify pair classifier")
    hbad = vbad = hmax = vmax_d = 0
    for r in range(h):
        line = arr[r * w:(r + 1) * w]
        b, m = bad_pairs(line[1:], line[:-1])
        hbad += b
        hmax = max(hmax, m)
        if r + 1 < h:
            b, m = bad_pairs(arr[(r + 1) * w:(r + 2) * w], line)
            vbad += b
            vmax_d = max(vmax_d, m)
    del arr, raster
    got = {
        "fill_count": fill, "zero_count": zero, "gt255_count": gt255, "negative_valid_count": negative,
        "valid_count": valid, "valid_max": vmax, "valid_min": vmin, "distinct_valid": len(distinct),
        "top_value": top_value, "h_pairs_gt_step": hbad, "v_pairs_gt_step": vbad,
        "h_max_abs_diff": hmax, "v_max_abs_diff": vmax_d,
        "min_value_stored": B.FILL if fill else vmin, "max_value_stored": vmax,
    }
    for key, value in got.items():
        if row.get(key) != value:
            fail(f"{sample.name}: recomputed {key}={value} != index {row.get(key)}")
    ff = fill / n
    lo, hi = B.FILL_FRACTION_RANGE
    zlo, zhi = B.ZERO_OF_VALID_RANGE
    if valid < B.MIN_VALID or not lo <= ff <= hi or negative:
        fail(f"{sample.name}: valid={valid} fill={ff:.4f} negative={negative}")
    if not zlo <= zero / valid <= zhi:
        fail(f"{sample.name}: zero fraction of valid {zero / valid:.4f}")
    if len(distinct) < B.MIN_DISTINCT_VALID or vmax < B.MIN_VALID_MAX:
        fail(f"{sample.name}: degenerate distinct={len(distinct)} max={vmax}")
    if top_count / n >= B.MAX_SINGLE_VALUE_FRACTION:
        fail(f"{sample.name}: value {top_value} covers {top_count / n:.3f}")
    if max(hbad, vbad) > B.MAX_LIPSCHITZ_VIOLATION * valid:
        fail(f"{sample.name}: Lipschitz violations h={hbad} v={vbad}")
    if abs(ff - float(p["ovr_fill"])) > B.MAX_OVERVIEW_FILL_DELTA:
        fail(f"{sample.name}: fill {ff:.4f} vs overview {p['ovr_fill']}")
    total_values += n
    total_bytes += 2 * n
    total_gt255 += gt255
    print(f"verified {sample.name} shape={h}x{w} fill={ff:.4f} zero/valid={zero / valid:.4f} "
          f"gt255={gt255 / n:.4f} range={vmin}..{vmax} distinct={len(distinct)} top={top_value}@{top_count / n:.3f} "
          f"lip_bad h={hbad} v={vbad} maxdiff h={hmax} v={vmax_d}")

if total_gt255 / total_values < B.MIN_DATASET_GT255_FRACTION:
    fail(f"dataset gt255 fraction {total_gt255 / total_values:.4f}")
if total_bytes > 1_000_000_000:
    fail(f"primary bytes {total_bytes} > 1e9")
manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
series = [s for s in manifest["series"] if s["id"] == B.SERIES_ID]
if len(series) != 1 or series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
    fail(f"manifest sample_count/total_size_bytes disagree with realized {len(rows)}/{total_bytes}")
print(f"verify ok dataset={B.DATASET_ID} samples={len(rows)} values={total_values} bytes={total_bytes} "
      f"gt255_fraction={total_gt255 / total_values:.4f}")
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
