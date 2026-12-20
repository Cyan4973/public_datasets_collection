#!/usr/bin/env bash
# Decode the downloaded NYGC 30x VCF window ranges and emit one uint16
# vector of the hom-alt genotype likelihood PL[1/1] (FORMAT/PL Number=G
# index 2) of every called sample, in sample-column order, per complete
# biallelic site record. The full PL triplet is parsed and validated; only
# element 2 is stored.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="igsr_1kg_nygc30x_vcf_genotype_pl_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID PYTHONDONTWRITEBYTECODE=1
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

sys.dont_write_bytecode = True
recipe_dir = Path(os.environ["RECIPE_DIR"])
sys.path.insert(0, str(recipe_dir / "scripts"))
import nygc_pl as P  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = "pl_homalt_u16"
MAX_PRIMARY_BYTES = 1_000_000_000
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_dir = data_root / "index" / DATASET_ID
filt_dir = data_root / "filtered" / DATASET_ID

P.self_test()


def read_tsv(path: Path) -> list[dict]:
    lines = path.read_text(encoding="ascii").splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


chroms = read_tsv(recipe_dir / "chromosomes.tsv")
windows = read_tsv(recipe_dir / "windows.tsv")
if len(chroms) != 22 or len(windows) != 44:
    raise SystemExit("recipe tables must list 22 autosomes and 44 windows")
for c in chroms:
    hdr = dl / "header" / f"{c['chrom']}.header_0_{int(c['header_range_bytes']) - 1}.bgzf"
    P.check_header(hdr.read_bytes(), c["chrom"])
print(f"headers_ok autosomes=22 sample_columns={P.N_SAMPLES} column_order_sha256={P.CHROM_LINE_SHA256}")

# clear the whole samples/<id>/ tree so a renamed series leaves no stale dir
for d in (out_dir.parent, index_dir, filt_dir):
    if d.exists():
        shutil.rmtree(d)
for d in (out_dir, index_dir, filt_dir):
    d.mkdir(parents=True)

rows: list[dict] = []
hist: collections.Counter = collections.Counter()
skips = collections.Counter()
filters = collections.Counter()
formats = collections.Counter()
sample_counts = collections.Counter()
per_window = []
range_sha = {}
total_bytes = 0

for w in windows:
    chrom, k = w["chrom"], w["k"]
    rng = dl / "ranges" / f"{chrom}_k{k}_{w['block_offset']}.bgzf"
    data = rng.read_bytes()
    if len(data) != int(w["range_bytes"]):
        raise SystemExit(f"{rng.name}: size {len(data)} != {w['range_bytes']}")
    range_sha[rng.name] = hashlib.sha256(data).hexdigest()
    if w["sha256"] != range_sha[rng.name]:
        raise SystemExit(f"{rng.name}: sha256 does not match windows.tsv pin")
    if P.bgzf_bsize(data, 0) is None:
        raise SystemExit(f"{rng.name}: range does not start on a BGZF block")
    lines = P.window_lines(data)
    if not lines:
        raise SystemExit(f"{rng.name}: no complete records")
    first_pos = int(lines[0].split(b"\t", 2)[1])
    if first_pos != int(w["first_pos"]):
        raise SystemExit(f"{rng.name}: first record pos {first_pos} != pinned {w['first_pos']}")
    emitted = 0
    prev_pos = 0
    pos_lo = pos_hi = None
    wskips = collections.Counter()
    for li, line in enumerate(lines):
        meta, arr, skip, cnt = P.parse_record(line, chrom)
        if meta["pos"] < prev_pos:
            raise SystemExit(f"{rng.name}: positions not sorted at line {li}")
        prev_pos = meta["pos"]
        if skip:
            skips[skip] += 1
            wskips[skip] += 1
            continue
        filters[meta["filter"]] += 1
        formats[meta["format"]] += 1
        sample_counts.update(cnt)
        counts = collections.Counter(arr)
        hist.update(counts)
        payload = P.pl_bytes(arr)
        name = f"{chrom}_k{k}_l{li:04d}_pos{meta['pos']}.u16"
        path = out_dir / name
        path.write_bytes(payload)
        total_bytes += len(payload)
        if total_bytes > MAX_PRIMARY_BYTES:
            raise SystemExit("primary output would exceed 1,000,000,000 bytes")
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": path.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(arr),
            "natural_record_kind": "vcf_biallelic_site_record_per_sample_pl_homalt",
            "sample_geometry": "called_sample_vector",
            "sample_rank": 1,
            "sample_axes": ["called_vcf_sample_column"],
            "chrom": chrom,
            "pos": meta["pos"],
            "window_k": int(k),
            "range_line": li,
            "filter": meta["filter"],
            "ref_len": meta["ref_len"],
            "format": meta["format"],
            "called_samples": cnt["called"],
            "pl_missing_samples": cnt["pl_missing"],
            "nocall_with_pl_samples": cnt["nocall_with_pl"],
            "min": min(arr),
            "max": max(arr),
            "zero_share": round(counts.get(0, 0) / len(arr), 6),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        emitted += 1
        pos_lo = meta["pos"] if pos_lo is None else pos_lo
        pos_hi = meta["pos"]
    per_window.append({"range": rng.name, "complete_records": len(lines), "emitted": emitted,
                       "skipped": dict(wskips), "pos_first": pos_lo, "pos_last": pos_hi,
                       "sha256": range_sha[rng.name]})
    print(f"window {rng.name}: complete_records={len(lines)} emitted={emitted} "
          f"skipped={dict(wskips)} pos={pos_lo}-{pos_hi}")

if not rows:
    raise SystemExit("no samples emitted")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")

n_vals = sum(hist.values())
agg = hashlib.sha256()
for r in rows:
    agg.update(bytes.fromhex(r["sha256"]))
stats = {
    "dataset_id": DATASET_ID,
    "sample_count": len(rows),
    "total_size_bytes": total_bytes,
    "value_count": n_vals,
    "median_sample_values": statistics.median(r["value_count"] for r in rows),
    "min_sample_values": min(r["value_count"] for r in rows),
    "max_value": max(hist),
    "share_zero": round(hist[0] / n_vals, 6),
    "top_value_share": round(max(hist.values()) / n_vals, 6),
    "share_above_255": round(sum(c for v, c in hist.items() if v > 255) / n_vals, 6),
    "distinct_values": len(hist),
    "top_values": [{"value": v, "count": c, "share": round(c / n_vals, 6)} for v, c in hist.most_common(20)],
    "sample_field_counts": dict(sample_counts),
    "skipped_records": dict(skips),
    "filter_counts": dict(filters),
    "format_layouts": dict(formats),
    "windows": per_window,
    "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
}
(filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
print(json.dumps({k: stats[k] for k in ("sample_count", "total_size_bytes", "value_count",
      "median_sample_values", "min_sample_values", "max_value", "share_zero", "top_value_share", "share_above_255",
      "distinct_values", "sample_field_counts", "skipped_records", "filter_counts",
      "aggregate_sha256_of_sample_sha256s")}, indent=1))
PY
echo "[$(date -Is)] build done dataset=$DATASET_ID"
