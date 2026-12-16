#!/usr/bin/env bash
# Build little-endian int32 samples of 4DN Hi-C contact coordinates: for each of the
# 31 pinned RAD21-AID HCT-116 replicate .pairs.gz files, one pos1 sample holding the
# 1-based bp first-mate coordinate of every contact row in native file order
# (sorted chr1-chr2-pos1-pos2, upper triangle). Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fourdn_hct116_rad21aid_hic_pairs_positions_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/pairs.py" selftest

DATA_ROOT="$DATA_ROOT" SCRIPTS="$RECIPE_DIR/scripts" python3 -I -B - <<'PY'
import hashlib
import json
import os
import shutil
import statistics
import sys
from pathlib import Path

sys.path.insert(0, os.environ["SCRIPTS"])
import pairs

DATASET_ID = "fourdn_hct116_rad21aid_hic_pairs_positions_i32"
# pos2 (column 5) is parsed and validated but not emitted: Strict v2 measured it as a
# compression/feature clone of existing near-incompressible 32-bit families.
SERIES = {
    "pos1": ("hic_contact_pos1_i32", "pos1 (column 3)"),
}
EXPECTED_FILES = 31
MAX_PRIMARY_BYTES = 1_000_000_000

root = Path(os.environ["DATA_ROOT"])
dl = root / "downloads" / DATASET_ID / "pairs"
sample_root = root / "samples" / DATASET_ID
index_dir = root / "index" / DATASET_ID
filter_dir = root / "filtered" / DATASET_ID
lines = open(Path(os.environ["SCRIPTS"]) / "selection.tsv", encoding="utf-8").read().splitlines()
hdr = lines[0].split("\t")
sel = [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l.strip()]
if len(sel) != EXPECTED_FILES:
    raise SystemExit(f"selection has {len(sel)} files, expected {EXPECTED_FILES}")

if sample_root.exists():
    shutil.rmtree(sample_root)
for sid, _ in SERIES.values():
    (sample_root / sid).mkdir(parents=True)
index_dir.mkdir(parents=True, exist_ok=True)
filter_dir.mkdir(parents=True, exist_ok=True)

rows = []
per_file = []
total = 0
for ordinal, s in enumerate(sel, 1):
    path = dl / f"{s['accession']}.pairs.gz"
    if not path.is_file() or path.stat().st_size != int(s["file_size"]):
        raise SystemExit(f"missing or wrong-size {path}; run download.sh first")
    marker = path.with_name(path.name + ".md5ok")
    if not marker.is_file() or marker.read_text().strip() != s["md5sum"]:
        raise SystemExit(f"{path.name}: md5 marker missing or stale; run download.sh")
    header, p1, p2, st = pairs.parse_pairs(path)
    n = st["rows"]
    if n < 1000:
        raise SystemExit(f"{s['accession']}: only {n} rows")
    qc = int(s["pairsqc_total_reads"]) if s["pairsqc_total_reads"] else None
    if qc != n:
        raise SystemExit(f"{s['accession']}: {n} rows != portal pairsqc Total reads {qc}")
    stem = f"{ordinal:02d}_{s['condition_slug']}__{s['accession']}.i32"
    info = {"accession": s["accession"], "condition": s["condition"], "rows": n,
            "pairsqc_total_reads": qc, "rows_equal_pairsqc_total_reads": qc == n, **st}
    if p1 == p2:
        raise SystemExit(f"{s['accession']}: pos1 identical to pos2")
    for key, arr in (("pos1", p1),):
        sid, field = SERIES[key]
        lo, hi = min(arr), max(arr)
        if lo == hi:
            raise SystemExit(f"{s['accession']} {key}: constant")
        data = pairs.to_le_bytes(arr)
        out = sample_root / sid / stem
        out.write_bytes(data)
        total += len(data)
        if total > MAX_PRIMARY_BYTES:
            raise SystemExit(f"primary output exceeds cap: {total}")
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": sid,
            "role": "primary",
            "sample_path": out.relative_to(root).as_posix(),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": n,
            "natural_record_kind": "4dn_hic_replicate_contact_list_pairs_file",
            "source_format": "4DN DCIC pairs v1.0 (BGZF .pairs.gz)",
            "source_field": field,
            "accession": s["accession"],
            "experiment": s["experiment"],
            "condition": s["condition"],
            "replicate_info": s["replicate_info"],
            "source_file_size": int(s["file_size"]),
            "source_md5": s["md5sum"],
            "pairsqc_total_reads": qc,
            "intra_chromosomal_rows": st["intra_chromosomal_rows"],
            "inter_chromosomal_rows": st["inter_chromosomal_rows"],
            "chromosome_pair_blocks": st["blocks"],
            "min": lo,
            "max": hi,
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    per_file.append(info)
    print(f"{ordinal:02d} {s['accession']} rows={n} pairsqc={qc} blocks={st['blocks']} "
          f"intra={st['intra_chromosomal_rows']} types={st['pair_types']} cond='{s['condition']}'")

counts = [f["rows"] for f in per_file]
stats = {
    "dataset_id": DATASET_ID,
    "files": len(per_file),
    "rows_total": sum(counts),
    "rows_min": min(counts), "rows_median": statistics.median(counts), "rows_max": max(counts),
    "files_rows_equal_pairsqc_total_reads": sum(1 for f in per_file if f["rows_equal_pairsqc_total_reads"]),
    "primary_bytes": total,
    "series": {sid: {"sample_count": sum(1 for r in rows if r["series_id"] == sid),
                     "total_size_bytes": sum(r["sample_size_bytes"] for r in rows if r["series_id"] == sid)}
               for sid, _ in SERIES.values()},
    "per_file": per_file,
}
(filter_dir / "build_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")
print(json.dumps({k: v for k, v in stats.items() if k != "per_file"}, indent=1))
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
