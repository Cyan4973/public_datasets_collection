#!/usr/bin/env bash
# Decode the 92 downloaded BGZF windows of the two HG008 Roche SBX-D BAMs and
# emit one uint8 QUAL stream (primary records, stored record order) per window.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg008_roche_sbx_duplex_base_quality_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I - <<'PY'
from __future__ import annotations

import hashlib
import json
import os
import shutil
import statistics
import sys
from pathlib import Path

recipe_dir = Path(os.environ["RECIPE_DIR"])
sys.path.insert(0, str(recipe_dir / "scripts"))
import sbx_bam as S  # noqa: E402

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


bams = {b["bam"]: b for b in read_tsv(recipe_dir / "bams.tsv")}
windows = read_tsv(recipe_dir / "windows.tsv")
if sorted(bams) != ["normal", "tumor"] or len(windows) != 92:
    raise SystemExit("recipe tables must list 2 BAMs and 92 windows")

for name, b in bams.items():
    hdr = dl / "header" / f"{b['file']}.header_0_{int(b['header_bytes']) - 1}.bgzf"
    if hashlib.sha256(hdr.read_bytes()).hexdigest() != b["header_sha256"]:
        raise SystemExit(f"{hdr.name}: sha256 differs from bams.tsv")
    text, refs = S.parse_header(str(hdr))
    rg = S.check_header(text, refs)
    print(f"header_ok bam={name} PL={rg['PL'].strip()} PM={rg['PM'].strip()} n_ref={len(refs)}")
    bams[name]["refs"] = refs

for d in (out_dir, index_dir, filt_dir):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)

rows: list[dict] = []
total = {"5": 0, "22": 0, "39": 0}
agg_counts = {k: 0 for k in S.new_stats()}
total_bytes = 0
per_bam = {"normal": 0, "tumor": 0}
for w in windows:
    bam, chrom, rid = w["bam"], w["chrom"], int(w["ref_id"])
    if bams[bam]["refs"][rid][0] != chrom:
        raise SystemExit(f"ref_id {rid} is not {chrom}")
    stem = f"{bam}_{chrom}_f{w['fraction']}_coff{w['start_coff']}"
    win = dl / "windows" / f"{stem}.bgzf"
    raw = win.read_bytes()
    if len(raw) != int(w["range_bytes"]):
        raise SystemExit(f"{win.name}: size {len(raw)} != {w['range_bytes']}")
    wsha = hashlib.sha256(raw).hexdigest()
    if w["sha256"] != "-" and w["sha256"] != wsha:
        raise SystemExit(f"{win.name}: sha256 differs from windows.tsv pin")
    vals, st = S.decode_window(str(win), int(w["block_offset"]), rid)
    if len(set(vals)) < 2:
        raise SystemExit(f"{win.name}: constant QUAL stream")
    if st["value_count"] < 1_000_000:
        raise SystemExit(f"{win.name}: only {st['value_count']} values")
    path = out_dir / f"{stem}.u8"
    path.write_bytes(vals)
    total_bytes += len(vals)
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output would exceed 1,000,000,000 bytes")
    for k in total:
        total[k] += st["histogram"][k]
    for k in agg_counts:
        agg_counts[k] += st[k]
    per_bam[bam] += 1
    n = len(vals)
    rows.append({
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": path.relative_to(data_root).as_posix(),
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": n,
        "value_count": n,
        "natural_record_kind": "bgzf_block_window_of_coordinate_sorted_bam",
        "sample_geometry": "1d_sequence",
        "sample_rank": 1,
        "sample_axes": ["base_in_record_order"],
        "bam": bam,
        "source_file": bams[bam]["file"],
        "chrom": chrom,
        "window_fraction": w["fraction"],
        "start_voffset": int(w["start_voffset"]),
        "start_coff": int(w["start_coff"]),
        "end_coff": int(w["end_coff"]),
        "window_sha256": wsha,
        "first_pos_0based": st["first_pos"],
        "last_pos_0based": st["last_pos"],
        "records": st["records"],
        "kept_records": st["kept_records"],
        "dropped_secondary_supplementary": st["dropped_secondary_supplementary"],
        "dropped_missing_qual": st["dropped_missing_qual"],
        "min": min(vals),
        "max": max(vals),
        "count_q5": st["histogram"]["5"],
        "count_q22": st["histogram"]["22"],
        "count_q39": st["histogram"]["39"],
        "sha256": hashlib.sha256(vals).hexdigest(),
    })
    print(f"{stem}: records={st['records']} kept={st['kept_records']} values={n} "
          f"q5/q22/q39={st['histogram']['5']}/{st['histogram']['22']}/{st['histogram']['39']}")

with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")

n_vals = sum(total.values())
agg = hashlib.sha256()
for r in rows:
    agg.update(bytes.fromhex(r["sha256"]))
stats = {
    "dataset_id": DATASET_ID,
    "sample_count": len(rows),
    "samples_per_bam": per_bam,
    "total_size_bytes": total_bytes,
    "value_count": n_vals,
    "median_sample_values": statistics.median(r["value_count"] for r in rows),
    "min_sample_values": min(r["value_count"] for r in rows),
    "max_sample_values": max(r["value_count"] for r in rows),
    "histogram": total,
    "shares": {k: round(v / n_vals, 6) for k, v in total.items()},
    "record_counts": {k: agg_counts[k] for k in ("records", "kept_records",
                      "dropped_secondary_supplementary", "dropped_missing_qual",
                      "kept_reverse", "kept_unmapped_placed", "kept_duplicate_flagged",
                      "trailing_partial_bytes")},
    "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
}
(filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
print(json.dumps(stats, indent=1))
PY
echo "[$(date -Is)] build done dataset=$DATASET_ID"
