#!/usr/bin/env bash
# Decode the downloaded Pf7 VCF window ranges and emit one uint8 FORMAT/GQ
# vector (20,864 values, fixed sample-column order) per core-genome site record.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="malariagen_pf7_vcf_genotype_quality_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I - <<'PY'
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
sys.path.insert(0, str(recipe_dir / "scripts"))
import pf7_gq as P  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = DATASET_ID
MAX_PRIMARY_BYTES = 1_000_000_000
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_dir = data_root / "index" / DATASET_ID
filt_dir = data_root / "filtered" / DATASET_ID


def read_tsv(path: Path) -> list[dict]:
    lines = path.read_text(encoding="ascii").splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


chroms = read_tsv(recipe_dir / "chromosomes.tsv")
windows = read_tsv(recipe_dir / "windows.tsv")
if len(chroms) != 14 or len(windows) != 28:
    raise SystemExit("recipe tables must list 14 chromosomes and 28 windows")

for c in chroms:
    hdr = dl / "header" / f"{c['chrom']}.header_0_131071.bgzf"
    P.check_header(hdr.read_bytes(), c["chrom"])
print("headers_ok chromosomes=14 samples_per_record=20864 column_order_sha256=" + P.CHROM_LINE_SHA256)

for d in (out_dir, index_dir, filt_dir):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)

rows: list[dict] = []
hist = [0] * 256
skips = collections.Counter()
filters = collections.Counter()
formats = collections.Counter()
missing = collections.Counter()
per_window = []
total_bytes = 0

for w in windows:
    chrom, frac = w["chrom"], w["fraction"]
    rng = dl / "ranges" / f"{chrom}_f{frac}_w{w['tabix_window']}.bgzf"
    data = rng.read_bytes()
    if len(data) != int(w["range_bytes"]):
        raise SystemExit(f"{rng.name}: size {len(data)} != {w['range_bytes']}")
    lines = P.window_lines(data, int(w["block_offset"]))
    if not lines:
        raise SystemExit(f"{rng.name}: no complete records")
    first_pos = int(lines[0].split(b"\t", 2)[1])
    if first_pos != int(w["first_pos"]):
        raise SystemExit(f"{rng.name}: first record pos {first_pos} != pinned {w['first_pos']}")
    emitted = 0
    prev_pos = 0
    pos_lo = pos_hi = None
    for li, line in enumerate(lines):
        meta, gq, skip, miss = P.parse_record(line, chrom)
        if meta["pos"] < prev_pos:
            raise SystemExit(f"{rng.name}: positions not sorted at line {li}")
        prev_pos = meta["pos"]
        if skip:
            skips[skip] += 1
            continue
        counts = collections.Counter(gq)
        if len(counts) < 2:
            skips["constant_record"] += 1
            continue
        filters[meta["filter"]] += 1
        formats[meta["format"]] += 1
        missing.update(miss)
        for v, k in counts.items():
            hist[v] += k
        name = f"{chrom}_f{frac}_l{li:04d}_pos{meta['pos']}.u8"
        path = out_dir / name
        path.write_bytes(gq)
        total_bytes += len(gq)
        if total_bytes > MAX_PRIMARY_BYTES:
            raise SystemExit("primary output would exceed 1,000,000,000 bytes")
        valid = [v for v in counts if v != P.MISSING]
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
            "sample_size_bytes": len(gq),
            "value_count": len(gq),
            "natural_record_kind": "vcf_site_record_per_sample_genotype_quality",
            "sample_geometry": "fixed_sample_column_vector",
            "sample_rank": 1,
            "sample_axes": ["vcf_sample_column"],
            "chrom": chrom,
            "pos": meta["pos"],
            "window_fraction": frac,
            "range_line": li,
            "filter": meta["filter"],
            "ref_len": meta["ref_len"],
            "n_alt": meta["n_alt"],
            "format": meta["format"],
            "missing_value": P.MISSING,
            "missing_count": counts.get(P.MISSING, 0),
            "min_valid": min(valid) if valid else None,
            "max_valid": max(valid) if valid else None,
            "dominant_value": top_v,
            "dominant_share": round(top_k / len(gq), 6),
            "sha256": hashlib.sha256(gq).hexdigest(),
        })
        emitted += 1
        pos_lo = meta["pos"] if pos_lo is None else pos_lo
        pos_hi = meta["pos"]
    per_window.append({"range": rng.name, "complete_records": len(lines), "emitted": emitted,
                       "pos_first": pos_lo, "pos_last": pos_hi})
    print(f"window {rng.name}: complete_records={len(lines)} emitted={emitted} pos={pos_lo}-{pos_hi}")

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
stats = {
    "dataset_id": DATASET_ID,
    "sample_count": len(rows),
    "total_size_bytes": total_bytes,
    "value_count": n_vals,
    "median_sample_values": statistics.median(r["value_count"] for r in rows),
    "share_gq99": round(hist[99] / n_vals, 6),
    "share_missing_255": round(hist[255] / n_vals, 6),
    "max_record_dominant_share": max(r["dominant_share"] for r in rows),
    "top_values": [{"value": v, "count": k, "share": round(k / n_vals, 6)} for k, v in top],
    "distinct_values": sum(1 for k in hist if k),
    "histogram": {str(v): k for v, k in enumerate(hist) if k},
    "missing_breakdown": dict(missing),
    "skipped_records": dict(skips),
    "filter_counts": dict(filters),
    "format_layouts": dict(formats),
    "windows": per_window,
    "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
}
(filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
print(json.dumps({k: stats[k] for k in ("sample_count", "total_size_bytes", "value_count",
      "median_sample_values", "share_gq99", "share_missing_255", "max_record_dominant_share",
      "distinct_values", "missing_breakdown", "skipped_records", "filter_counts",
      "aggregate_sha256_of_sample_sha256s")}, indent=1))
PY
echo "[$(date -Is)] build done dataset=$DATASET_ID"
