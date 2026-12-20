#!/usr/bin/env bash
# Build raw uint8 samples of PacBio Revio HiFi per-base binned consensus
# quality values: one sample per complete unaligned HiFi read (BAM record)
# of the two pinned 64 MiB hifi_reads BAM prefixes, QUAL copied unchanged.
# Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg002_pacbio_revio_hifi_binned_qv_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Parser self-test on synthetic BAMs before touching real data.
python3 -I -B "$RECIPE_DIR/scripts/selftest.py"

DATA_ROOT="$DATA_ROOT" SCRIPTS="$RECIPE_DIR/scripts" python3 -I -B - <<'PY'
import collections
import csv
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import sys
from pathlib import Path

sys.path.insert(0, os.environ["SCRIPTS"])
import revio_bam as rb

DATASET_ID = "giab_hg002_pacbio_revio_hifi_binned_qv_u8"
SERIES_ID = "hifi_read_binned_qv_u8"
PREFIX_BYTES = 67108864
MAX_PRIMARY_BYTES = 1_000_000_000

root = Path(os.environ["DATA_ROOT"])
download_dir = root / "downloads" / DATASET_ID
sample_root = root / "samples" / DATASET_ID
index_dir = root / "index" / DATASET_ID
filter_dir = root / "filtered" / DATASET_ID
pinned = list(csv.DictReader(open(Path(os.environ["SCRIPTS"]) / "sources.tsv", encoding="utf-8"), delimiter="\t"))
inv_path = download_dir / "prefix_inventory.tsv"
if not inv_path.is_file():
    raise SystemExit(f"missing {inv_path}; run download.sh first")
inventory = list(csv.DictReader(open(inv_path, encoding="utf-8"), delimiter="\t"))
key = lambda r: (r["ordinal"], r["movie"], r["file_name"], r["full_size_bytes"], r["md5"])
if [key(r) for r in inventory] != [key(r) for r in pinned]:
    raise SystemExit("prefix_inventory.tsv does not match scripts/sources.tsv")
for inv, pin in zip(inventory, pinned):
    if pin["prefix_sha256"] not in ("", "-") and pin["prefix_sha256"] != inv["prefix_sha256"]:
        raise SystemExit(f"{inv['ordinal']}: prefix sha256 differs from the pin in sources.tsv")


def rel(path: Path) -> str:
    return path.relative_to(root).as_posix()


if sample_root.exists():
    shutil.rmtree(sample_root)
(sample_root / SERIES_ID).mkdir(parents=True)
index_dir.mkdir(parents=True, exist_ok=True)
filter_dir.mkdir(parents=True, exist_ok=True)

rows = []
per_file = []
lengths = []
hist = collections.Counter()
dropped_missing_qual = 0
dropped_constant = 0
total_bytes = 0

for inv in inventory:
    ordinal, movie = inv["ordinal"], inv["movie"]
    path = download_dir / inv["prefix_file"]
    data = path.read_bytes()
    if len(data) != PREFIX_BYTES:
        raise SystemExit(f"{path.name}: size {len(data)} != {PREFIX_BYTES}")
    if hashlib.sha256(data).hexdigest() != inv["prefix_sha256"]:
        raise SystemExit(f"{path.name}: sha256 differs from prefix_inventory.tsv")
    reader = rb.BamPrefixReader(data)
    text = reader.read_header()
    problems = rb.header_problems(text, movie)
    if reader.references:
        problems.append(f"{len(reader.references)} reference sequences (expected unaligned)")
    if problems:
        raise SystemExit(f"{ordinal} {movie}: header outside the contract: {problems}")
    rg_id = rb.rg_fields(text)[0]["ID"]
    name_re = re.compile(r"^" + re.escape(movie) + r"/(\d+)/ccs$")
    zmws = set()
    n_rec = 0
    n_emit = 0
    file_hist = collections.Counter()
    for rec in reader.records():
        n_rec += 1
        m = name_re.match(rec["name"])
        if not m:
            raise SystemExit(f"{ordinal}: unexpected read name pattern in record {n_rec}")
        zmw = int(m.group(1))
        if zmw in zmws:
            raise SystemExit(f"{ordinal}: duplicate ZMW in record {n_rec}")
        zmws.add(zmw)
        if rec["flag"] != 4 or rec["ref_id"] != -1:
            raise SystemExit(f"{ordinal} record {n_rec}: not unaligned (flag={rec['flag']})")
        aux = rec["aux"]
        if aux.get("RG") != ("Z", rg_id):
            raise SystemExit(f"{ordinal} record {n_rec}: read group {aux.get('RG')} != {rg_id}")
        rq = aux.get("rq", (None, None))[1]
        if not isinstance(rq, float) or rq < 0.99:
            raise SystemExit(f"{ordinal} record {n_rec}: rq={rq!r} is not a HiFi (>= Q20) read")
        qual = rec["qual"]
        if rec["l_seq"] <= 0 or len(qual) != rec["l_seq"]:
            raise SystemExit(f"{ordinal} record {n_rec}: QUAL length {len(qual)} vs l_seq {rec['l_seq']}")
        if qual.count(0xFF) == len(qual):
            dropped_missing_qual += 1
            continue
        bad = rb.off_lattice_bytes(qual)
        if bad:
            raise SystemExit(f"{ordinal} record {n_rec}: QUAL values {sorted(set(bad))[:8]} off the lattice {rb.QV_LATTICE}")
        if qual.count(qual[0]) == len(qual):
            dropped_constant += 1
            continue
        total_bytes += len(qual)
        if total_bytes > MAX_PRIMARY_BYTES:
            raise SystemExit(f"primary output exceeds cap: {total_bytes}")
        out = sample_root / SERIES_ID / f"{ordinal}_{movie}_r{n_rec:05d}.bin"
        out.write_bytes(qual)
        counts = {v: qual.count(v) for v in rb.QV_LATTICE}
        file_hist.update(counts)
        lengths.append(len(qual))
        n_emit += 1
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "role": "primary",
                "sample_path": rel(out),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(qual),
                "value_count": len(qual),
                "sample_geometry": "per_base_hifi_read_sequence_1d",
                "sample_rank": 1,
                "sample_axes": ["called_base"],
                "natural_record_kind": "pacbio_hifi_read_bam_record_qual",
                "source_file_ordinal": int(ordinal),
                "movie": movie,
                "record_ordinal": n_rec,
                "zmw": zmw,
                "read_quality_rq": round(rq, 6),
                "qv_min": min(qual),
                "qv_max": max(qual),
                "qv_distinct": sum(1 for v in counts.values() if v),
                "qv40_fraction": round(counts[40] / len(qual), 6),
            }
        )
    hist.update(file_hist)
    per_file.append(
        {
            "ordinal": ordinal,
            "movie": movie,
            "bgzf_members_used": reader.members_used,
            "decompressed_tail_bytes_dropped": reader.leftover_bytes,
            "complete_records": n_rec,
            "samples": n_emit,
            "values": sum(file_hist.values()),
            "qv_histogram": {str(k): file_hist[k] for k in rb.QV_LATTICE},
        }
    )
    print(f"file {ordinal} {movie}: records={n_rec} samples={n_emit} values={sum(file_hist.values())} tail_dropped={reader.leftover_bytes}")

if len(per_file) != 2 or any(f["samples"] < 1000 for f in per_file):
    raise SystemExit("expected >= 1000 samples from each of the 2 SMRT cells")
if len(lengths) < 2000 or statistics.median(lengths) < 1000:
    raise SystemExit("too few samples or median read length below floor")
tot = sum(hist.values())
if tot != total_bytes:
    raise SystemExit("histogram total does not match primary bytes")
missing = [v for v in rb.QV_LATTICE if hist[v] == 0]
if missing:
    raise SystemExit(f"lattice levels never observed: {missing}")
h0 = -sum((c / tot) * math.log2(c / tot) for c in hist.values() if c)
q = statistics.quantiles(lengths, n=20)
stats = {
    "dataset_id": DATASET_ID,
    "series_id": SERIES_ID,
    "prefix_bytes_per_file": PREFIX_BYTES,
    "files_used": len(per_file),
    "complete_records": sum(f["complete_records"] for f in per_file),
    "samples": len(lengths),
    "primary_bytes": total_bytes,
    "dropped_missing_qual_0xff": dropped_missing_qual,
    "dropped_constant_qual": dropped_constant,
    "length_min": min(lengths),
    "length_p05": q[0],
    "length_median": statistics.median(lengths),
    "length_p95": q[18],
    "length_max": max(lengths),
    "qv_lattice": list(rb.QV_LATTICE),
    "qv_histogram": {str(k): hist[k] for k in rb.QV_LATTICE},
    "qv_fraction": {str(k): round(hist[k] / tot, 6) for k in rb.QV_LATTICE},
    "order0_entropy_bits": round(h0, 4),
    "per_file": per_file,
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for row in rows:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
print(json.dumps({k: v for k, v in stats.items() if k != "per_file"}, indent=1))
print(f"series {SERIES_ID}: sample_count={len(lengths)} total_size_bytes={total_bytes}")
print(f"built_samples={len(rows)} primary_bytes={total_bytes}")
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
