#!/usr/bin/env bash
# Build raw uint8 samples of ONT dorado per-CpG base-modification
# probabilities: for every complete primary record of the 66 pinned modBAM
# prefixes with at least 1,000 CpG calls, split the BAM ML (B:C) array by its
# MM blocks and write the C+m (5mC) and C+h (5hmC) values unchanged as one
# sample each. Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

DATA_ROOT="$DATA_ROOT" SCRIPTS="$RECIPE_DIR/scripts" python3 -I -B - <<'PY'
import collections
import csv
import hashlib
import json
import os
import shutil
import statistics
import sys
from pathlib import Path

sys.path.insert(0, os.environ["SCRIPTS"])
import ont_modbam as om

DATASET_ID = "hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8"
SERIES = {"m": "ont_cpg_5mc_ml_prob_u8", "h": "ont_cpg_5hmc_ml_prob_u8"}
MOD_NAME = {"m": "5mC", "h": "5hmC"}
PREFIX_BYTES = 58720256
MIN_CALLS = 1000
EXPECTED_FILES = 66
MAX_PRIMARY_BYTES = 1_000_000_000
GEOMETRY = "per_cpg_call_along_read_1d"
RECORD_KIND = "ont_read_bam_record_modbase_ml_block"

root = Path(os.environ["DATA_ROOT"])
download_dir = root / "downloads" / DATASET_ID
sample_root = root / "samples" / DATASET_ID
index_dir = root / "index" / DATASET_ID
filter_dir = root / "filtered" / DATASET_ID
pinned = list(csv.DictReader(open(Path(os.environ["SCRIPTS"]) / "bams.tsv", encoding="utf-8"), delimiter="\t"))
inv_path = download_dir / "prefix_inventory.tsv"
if not inv_path.is_file():
    raise SystemExit(f"missing {inv_path}; run download.sh first")
inventory = list(csv.DictReader(open(inv_path, encoding="utf-8"), delimiter="\t"))
if [(r["ordinal"], r["key"], r["etag"], r["size_bytes"]) for r in pinned] != [
    (r["ordinal"], r["key"], r["etag"], r["full_size_bytes"]) for r in inventory
]:
    raise SystemExit("prefix_inventory.tsv does not match scripts/bams.tsv")


def rel(path: Path) -> str:
    return path.relative_to(root).as_posix()


if sample_root.exists():
    shutil.rmtree(sample_root)
for sid in SERIES.values():
    (sample_root / sid).mkdir(parents=True)
index_dir.mkdir(parents=True, exist_ok=True)
filter_dir.mkdir(parents=True, exist_ok=True)

rows = []
per_file = []
skipped_files = []
lengths = {k: [] for k in SERIES}
read_lengths = []
hist = {k: collections.Counter() for k in SERIES}
dropped_constant = collections.Counter()
skip_reasons = collections.Counter()
block_orders = collections.Counter()
mm_modes = collections.Counter()
total_bytes = 0
all_calls_per_read = []

for inv in inventory:
    ordinal, individual = inv["ordinal"], inv["individual"]
    path = download_dir / inv["prefix_file"]
    data = path.read_bytes()
    if len(data) != PREFIX_BYTES:
        raise SystemExit(f"{path.name}: size {len(data)} != {PREFIX_BYTES}")
    if hashlib.sha256(data).hexdigest() != inv["prefix_sha256"]:
        raise SystemExit(f"{path.name}: sha256 differs from prefix_inventory.tsv")
    reader = om.BamPrefixReader(data)
    text = reader.read_header()
    problems = om.header_problems(text, individual)
    if reader.references:
        problems.append(f"{len(reader.references)} reference sequences (expected unaligned)")
    if problems:
        skipped_files.append({"ordinal": ordinal, "individual": individual, "problems": problems})
        print(f"SKIP {ordinal} {individual}: {problems}")
        continue
    rgs = om.rg_ids(text)
    n_rec = 0
    fc = collections.Counter()
    for rec in reader.records():
        n_rec += 1
        if rec["flag"] & 0x900:
            fc["secondary_or_supplementary"] += 1
            continue
        rg = rec["aux"].get("RG")
        if rg is None or rg[1] not in rgs:
            raise SystemExit(f"{ordinal} record {n_rec}: read group {rg} not in header")
        try:
            h_ml, m_ml, order = om.ml_5hmc_5mc(rec)
        except om.MMError as exc:
            reason = str(exc).split(" (")[0].split(" [")[0]
            fc["mm_ml_skipped"] += 1
            skip_reasons[reason] += 1
            continue
        fc["valid_mm_ml"] += 1
        all_calls_per_read.append(len(m_ml))
        block_orders[order] += 1
        mm_modes.update(order.split(";"))
        if len(m_ml) < MIN_CALLS:
            fc["below_min_calls"] += 1
            continue
        fc["kept_reads"] += 1
        read_lengths.append(rec["l_seq"])
        for code, arr in (("m", m_ml), ("h", h_ml)):
            sid = SERIES[code]
            if arr.count(arr[0]) == len(arr):
                dropped_constant[code] += 1
                continue
            total_bytes += len(arr)
            if total_bytes > MAX_PRIMARY_BYTES:
                raise SystemExit(f"primary output exceeds cap: {total_bytes}")
            out = sample_root / sid / f"{ordinal}_{individual}_r{n_rec:05d}.bin"
            out.write_bytes(arr)
            hist[code].update(arr)
            lengths[code].append(len(arr))
            fc[f"{code}_samples"] += 1
            rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "role": "primary",
                    "sample_path": rel(out),
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(arr),
                    "value_count": len(arr),
                    "sample_geometry": GEOMETRY,
                    "sample_rank": 1,
                    "sample_axes": ["cpg_call"],
                    "natural_record_kind": RECORD_KIND,
                    "modification": MOD_NAME[code],
                    "mm_block": f"C+{code}?",
                    "mm_block_order": order,
                    "source_file_ordinal": int(ordinal),
                    "individual": individual,
                    "record_ordinal": n_rec,
                    "read_length_bases": rec["l_seq"],
                    "value_min": min(arr),
                    "value_max": max(arr),
                    "value_distinct": len(set(arr)),
                }
            )
    per_file.append(
        {
            "ordinal": ordinal,
            "individual": individual,
            "read_groups": len(rgs),
            "bgzf_members_used": reader.members_used,
            "decompressed_tail_bytes_dropped": reader.leftover_bytes,
            "complete_records": n_rec,
            **dict(fc),
        }
    )
    print(f"file {ordinal} {individual}: records={n_rec} kept={fc['kept_reads']} below_min={fc['below_min_calls']} "
          f"mm_skipped={fc['mm_ml_skipped']} sec_supp={fc['secondary_or_supplementary']} tail_dropped={reader.leftover_bytes}")

if len(per_file) != EXPECTED_FILES:
    print(f"WARNING: only {len(per_file)} conforming files of {EXPECTED_FILES}; verify.sh will fail the claimed scope")


def summary(code):
    ls = lengths[code]
    q = statistics.quantiles(ls, n=20)
    h = hist[code]
    tot = sum(ls)
    return {
        "series_id": SERIES[code],
        "samples": len(ls),
        "total_values": tot,
        "length_min": min(ls),
        "length_p05": q[0],
        "length_median": statistics.median(ls),
        "length_p95": q[18],
        "length_max": max(ls),
        "dropped_constant": dropped_constant[code],
        "value_distinct": len(h),
        "value_mean": round(sum(k * v for k, v in h.items()) / tot, 3),
        "fraction_below_26 (p<0.1)": round(sum(v for k, v in h.items() if k < 26) / tot, 6),
        "fraction_above_229 (p>0.9)": round(sum(v for k, v in h.items() if k > 229) / tot, 6),
        "top_value_share": round(h.most_common(1)[0][1] / tot, 6),
        "top_values": h.most_common(10),
        "histogram": {str(k): h[k] for k in range(256) if h[k]},
    }


for code in SERIES:
    if len(lengths[code]) < 1000:
        raise SystemExit(f"only {len(lengths[code])} {MOD_NAME[code]} samples built")
    if statistics.median(lengths[code]) < 1000:
        raise SystemExit(f"median {MOD_NAME[code]} length below floor")
stats = {
    "dataset_id": DATASET_ID,
    "prefix_bytes_per_file": PREFIX_BYTES,
    "min_cpg_calls_per_read": MIN_CALLS,
    "files_used": len(per_file),
    "files_skipped": skipped_files,
    "individuals_used": len({f["individual"] for f in per_file}),
    "complete_records": sum(f["complete_records"] for f in per_file),
    "valid_mm_ml_reads": len(all_calls_per_read),
    "kept_reads": len(read_lengths),
    "calls_per_valid_read_median": statistics.median(all_calls_per_read),
    "share_of_valid_calls_kept": round(sum(c for c in all_calls_per_read if c >= MIN_CALLS) / sum(all_calls_per_read), 4),
    "kept_read_length_min": min(read_lengths),
    "kept_read_length_median": statistics.median(read_lengths),
    "mm_ml_skip_reasons": dict(skip_reasons),
    "mm_block_orders": dict(block_orders),
    "mm_block_modes": dict(mm_modes),
    "primary_bytes": total_bytes,
    "series": {code: summary(code) for code in SERIES},
    "per_file": per_file,
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for row in rows:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
brief = {k: v for k, v in stats.items() if k not in ("series", "per_file")}
brief["series"] = {c: {k: v for k, v in s.items() if k != "histogram"} for c, s in stats["series"].items()}
print(json.dumps(brief, indent=1))
for code, sid in SERIES.items():
    print(f"series {sid}: sample_count={len(lengths[code])} total_size_bytes={sum(lengths[code])}")
print(f"built_samples={len(rows)} primary_bytes={total_bytes}")
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
