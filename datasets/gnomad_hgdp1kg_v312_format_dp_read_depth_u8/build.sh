#!/usr/bin/env bash
# Decode the downloaded gnomAD v3.1.2 HGDP+1KG VCF site ranges and emit one
# uint8 FORMAT/DP vector (4,151 values, fixed sample-column order) per range:
# the first complete record at the tabix virtual offset, if its POS lies in
# that 16 kb window, it is not constant, at most half its values are missing,
# and at most 1% of its values are >= 255 (saturated to 254).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gnomad_hgdp1kg_v312_format_dp_read_depth_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I -B - <<'PY'
from __future__ import annotations

import collections
import hashlib
import json
import os
import shutil
import statistics
import sys
from pathlib import Path

recipe_dir = Path(os.environ["RECIPE_DIR"])
sys.dont_write_bytecode = True
sys.path.insert(0, str(recipe_dir / "scripts"))
import gnomad_dp as G  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = DATASET_ID
MAX_PRIMARY_BYTES = 1_000_000_000
EXPECTED_RANGES = 20664
NRK = "vcf_site_record_per_sample_read_depth"
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_dir = data_root / "index" / DATASET_ID
filt_dir = data_root / "filtered" / DATASET_ID

chroms = G.read_tsv(recipe_dir / "chromosomes.tsv")
plan = G.read_tsv(recipe_dir / "windows.tsv")
if len(chroms) != 22 or {c["chrom"] for c in chroms} != {f"chr{i}" for i in range(1, 23)}:
    raise SystemExit("chromosomes.tsv must list exactly chr1..chr22")
if len(plan) != EXPECTED_RANGES:
    raise SystemExit(f"windows.tsv lists {len(plan)} ranges, expected {EXPECTED_RANGES}")
if any(G.PENDING in (p["first_pos"], p["sha256"]) for p in plan):
    raise SystemExit("windows.tsv has pending first_pos/sha256 pins; pin them from sites.observed.tsv first")

for c in chroms:
    hdr = dl / "header" / f"{c['chrom']}.header_0_131071.bgzf"
    info = G.check_header(hdr.read_bytes(), c["chrom"], int(c["contig_length"]))
    if info["samples"] != G.N_SAMPLES:
        raise SystemExit(f"{c['chrom']}: header lists {info['samples']} samples")
print(f"headers_ok autosomes=22 samples_per_record={G.N_SAMPLES} column_order_sha256={G.CHROM_LINE_SHA256}")

for d in (out_dir, index_dir, filt_dir):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)

rows: list[dict] = []
hist = [0] * 256
skips = collections.Counter()
skip_by_chrom = collections.defaultdict(collections.Counter)
filters = collections.Counter()
formats = collections.Counter()
counters = collections.Counter()
emitted_by_chrom = collections.Counter()
total_bytes = 0
prev_key = None

for p in plan:
    chrom, win = p["chrom"], int(p["tabix_window"])
    key = (chrom, win)
    if prev_key is not None and prev_key[0] == chrom and win <= prev_key[1]:
        raise SystemExit(f"windows.tsv not sorted at {chrom} window {win}")
    prev_key = key
    rng = dl / "sites" / G.site_name(p)
    data = rng.read_bytes()
    if len(data) != int(p["range_bytes"]):
        raise SystemExit(f"{rng.name}: size {len(data)} != {p['range_bytes']}")
    if hashlib.sha256(data).hexdigest() != p["sha256"]:
        raise SystemExit(f"{rng.name}: sha256 differs from windows.tsv pin")
    rec, complete = G.first_record(data, int(p["block_offset"]))
    pos = G.prefix_pos(rec, chrom)
    if pos != int(p["first_pos"]):
        raise SystemExit(f"{rng.name}: first record pos {pos} != pinned {p['first_pos']}")
    reason = None
    if not complete:
        reason = "first_record_incomplete_in_range"
    elif not G.in_tabix_window(pos, win):
        reason = "first_record_outside_tabix_window"
    else:
        meta, dp, cnt = G.parse_record(rec, chrom)
        counts = collections.Counter(dp)
        miss = counts.get(G.MISSING, 0)
        if len(counts) < 2:
            reason = "constant_record"
        elif miss > G.MAX_MISSING_SHARE * G.N_SAMPLES:
            reason = "missing_share_above_0.5"
        elif cnt["saturated"] > G.MAX_SATURATED_SHARE * G.N_SAMPLES:
            reason = "saturated_share_above_0.01"
    if reason:
        skips[reason] += 1
        skip_by_chrom[chrom][reason] += 1
        continue
    filters[meta["filter"]] += 1
    formats[meta["format"]] += 1
    counters.update(cnt)
    for v, k in counts.items():
        hist[v] += k
    path = out_dir / f"{chrom}_w{win:05d}_pos{pos}.u8"
    path.write_bytes(dp)
    total_bytes += len(dp)
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output would exceed 1,000,000,000 bytes")
    valid = [v for v in counts if v != G.MISSING]
    top_v, top_k = counts.most_common(1)[0]
    rows.append({
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": path.relative_to(data_root).as_posix(),
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": len(dp),
        "value_count": len(dp),
        "natural_record_kind": NRK,
        "sample_geometry": "fixed_sample_column_vector",
        "sample_rank": 1,
        "sample_axes": ["vcf_sample_column"],
        "chrom": chrom,
        "pos": pos,
        "tabix_window": win,
        "filter": meta["filter"],
        "ref_len": meta["ref_len"],
        "n_alt": meta["n_alt"],
        "format": meta["format"],
        "missing_value": G.MISSING,
        "missing_count": miss,
        "saturated_count": cnt["saturated"],
        "min_valid": min(valid),
        "max_valid": max(valid),
        "dominant_value": top_v,
        "dominant_share": round(top_k / len(dp), 6),
        "sha256": hashlib.sha256(dp).hexdigest(),
    })
    emitted_by_chrom[chrom] += 1

if not rows:
    raise SystemExit("no samples emitted")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")

n_vals = sum(hist)
agg = hashlib.sha256()
for r in rows:
    agg.update(bytes.fromhex(r["sha256"]))
top = sorted(((k, v) for v, k in enumerate(hist) if k), reverse=True)[:12]
valid_n = n_vals - hist[G.MISSING]
cum = 0
median_dp = None
for v in range(255):
    cum += hist[v]
    if cum * 2 >= valid_n:
        median_dp = v
        break
stats = {
    "dataset_id": DATASET_ID,
    "planned_ranges": len(plan),
    "sample_count": len(rows),
    "total_size_bytes": total_bytes,
    "value_count": n_vals,
    "median_sample_values": statistics.median(r["value_count"] for r in rows),
    "median_valid_dp": median_dp,
    "share_missing_255": round(hist[G.MISSING] / n_vals, 6),
    "saturated_to_254": counters["saturated"],
    "missing_breakdown": {"missing_field": counters["missing_field"], "missing_dp": counters["missing_dp"]},
    "max_record_missing_share": round(max(r["missing_count"] for r in rows) / G.N_SAMPLES, 6),
    "max_record_dominant_share": max(r["dominant_share"] for r in rows),
    "top_values": [{"value": v, "count": k, "share": round(k / n_vals, 6)} for k, v in top],
    "distinct_values": sum(1 for k in hist if k),
    "histogram": {str(v): k for v, k in enumerate(hist) if k},
    "skipped_ranges": dict(skips),
    "skipped_by_chrom": {c: dict(v) for c, v in sorted(skip_by_chrom.items(), key=lambda x: int(x[0][3:]))},
    "emitted_by_chrom": {c: emitted_by_chrom[c] for c in sorted(emitted_by_chrom, key=lambda x: int(x[3:]))},
    "filter_counts": dict(filters),
    "format_layouts": dict(formats),
    "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
}
(filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
print(json.dumps({k: stats[k] for k in ("planned_ranges", "sample_count", "total_size_bytes", "value_count",
      "median_valid_dp", "share_missing_255", "saturated_to_254", "missing_breakdown",
      "max_record_missing_share", "max_record_dominant_share", "distinct_values", "skipped_ranges",
      "emitted_by_chrom", "filter_counts", "format_layouts", "aggregate_sha256_of_sample_sha256s")}, indent=1))
PY
echo "[$(date -Is)] build done dataset=$DATASET_ID"
