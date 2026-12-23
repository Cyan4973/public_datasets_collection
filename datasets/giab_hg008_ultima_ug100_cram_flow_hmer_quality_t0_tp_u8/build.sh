#!/usr/bin/env bash
# Build three per-base Ultima UG100 flow error-model series (QS, t0, tp) from
# the 60 pinned CRAM 3.0 data containers: one sample per container per series,
# primary records only, stored record order. Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg008_ultima_ug100_cram_flow_hmer_quality_t0_tp_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Decoder self-test on synthetic rANS streams and a synthetic CRAM container.
python3 -I -B "$RECIPE_DIR/scripts/selftest.py"
# The pinned containers must be exactly the documented .crai selection.
python3 -I -B "$RECIPE_DIR/scripts/select_containers.py" "$DATA_ROOT/downloads/$DATASET_ID" --check

DATA_ROOT="$DATA_ROOT" SCRIPTS="$RECIPE_DIR/scripts" python3 -I -B - <<'PY'
import collections, csv, hashlib, json, math, os, shutil, statistics, sys, time
from pathlib import Path

sys.path.insert(0, os.environ["SCRIPTS"])
import cram30 as c
import header_check as hc
import ultima_streams as u

DATASET_ID = "giab_hg008_ultima_ug100_cram_flow_hmer_quality_t0_tp_u8"
SERIES = [
    ("ug100_hmer_qual_qs_u8", "uint", "CRAM QS data series"),
    ("ug100_zero_hmer_qual_t0_u8", "uint", "tag t0:Z"),
    ("ug100_hmer_offset_tp_i8", "int", "tag tp:B:c"),
]
NRK = "cram30_data_container_primary_records"
MAX_PRIMARY_BYTES = 1_000_000_000

root = Path(os.environ["DATA_ROOT"])
scripts = Path(os.environ["SCRIPTS"])
ddir = root / "downloads" / DATASET_ID
sample_root = root / "samples" / DATASET_ID
index_dir = root / "index" / DATASET_ID
filter_dir = root / "filtered" / DATASET_ID
crams = list(csv.DictReader(open(scripts / "crams.tsv", encoding="utf-8"), delimiter="\t"))
pins = list(csv.DictReader(open(scripts / "containers.tsv", encoding="utf-8"), delimiter="\t"))
inv_path = ddir / "container_inventory.tsv"
if not inv_path.is_file():
    raise SystemExit(f"missing {inv_path}; run download.sh first")
inv = {r["sample_id"]: r for r in csv.DictReader(open(inv_path, encoding="utf-8"), delimiter="\t")}
if sorted(inv) != sorted(p["sample_id"] for p in pins):
    raise SystemExit("container_inventory.tsv does not match scripts/containers.tsv")
for cr in crams:
    hc.check_header_file(ddir / f"{cr['cram']}_header.cram", cr)

if sample_root.exists():
    shutil.rmtree(sample_root)
for sid, _, _ in SERIES:
    (sample_root / sid).mkdir(parents=True)
index_dir.mkdir(parents=True, exist_ok=True)
filter_dir.mkdir(parents=True, exist_ok=True)


def signed(b):
    return b - 256 if b > 127 else b


rows, per_container = [], []
hist = {sid: collections.Counter() for sid, _, _ in SERIES}
total_bytes = 0
t_start = time.time()
for p in pins:
    sample = p["sample_id"]
    buf = (ddir / "containers" / f"{sample}.cram_container").read_bytes()
    sha = hashlib.sha256(buf).hexdigest()
    if sha != inv[sample]["sha256"] or (p["sha256"] not in ("", "-") and sha != p["sha256"]):
        raise SystemExit(f"{sample}: sha256 differs from inventory/pin")
    t0_ = time.time()
    try:
        ch, block_info, qs, t0, tp, st = u.extract_walk(buf)
    except c.CramError as exc:
        raise SystemExit(f"{sample}: decode failed: {exc}")
    if (ch["ref_id"], ch["start"], ch["n_records"]) != (int(p["ref_id"]), int(p["ref_start"]), int(p["n_records"])):
        raise SystemExit(f"{sample}: container header differs from the pin")
    methods = collections.Counter(c.METHOD_NAMES[b[2]] for b in block_info)
    n = len(qs)
    if n < 1000:
        raise SystemExit(f"{sample}: only {n} values")
    data = {SERIES[0][0]: qs, SERIES[1][0]: t0, SERIES[2][0]: tp}
    for sid, kind, field in SERIES:
        blob = data[sid]
        out = sample_root / sid / f"{sample}.bin"
        out.write_bytes(blob)
        h = collections.Counter(blob)
        hist[sid].update(h)
        vals = [signed(k) for k in h] if kind == "int" else list(h)
        total_bytes += n
        rows.append({
            "dataset_id": DATASET_ID, "series_id": sid, "role": "primary",
            "sample_path": out.relative_to(root).as_posix(),
            "numeric_kind": kind, "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
            "natural_record_kind": NRK, "source_field": field,
            "sample_geometry": "per_base_concatenated_reads_1d", "sample_rank": 1, "sample_axes": ["called_base"],
            "cram": p["cram"], "chrom": p["chrom"], "ref_start": int(p["ref_start"]),
            "container_byte_offset": int(p["byte_offset"]), "container_records": st["records"],
            "primary_reads_kept": st["kept_reads"], "supplementary_skipped": st["supplementary"],
            "value_min": min(vals), "value_max": max(vals), "distinct_values": len(h),
            "top_value_fraction": round(max(h.values()) / n, 6),
        })
    per_container.append({"sample_id": sample, "values": n, "seconds": round(time.time() - t0_, 2),
                          "block_methods": dict(methods), **st})
    print(f"{sample}: records={st['records']} primary={st['primary']} supp={st['supplementary']} "
          f"kept={st['kept_reads']} values={n} blocks={dict(methods)} {time.time() - t0_:.1f}s")
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary output exceeds cap: {total_bytes}")

if len(per_container) != 60 or {r["sample_id"][0] for r in per_container} != {"N", "T"}:
    raise SystemExit("expected 60 containers from both CRAMs")
summary = {}
for sid, kind, _ in SERIES:
    hs = hist[sid]
    tot = sum(hs.values())
    h0 = -sum(v / tot * math.log2(v / tot) for v in hs.values())
    key = (lambda k: signed(k)) if kind == "int" else (lambda k: k)
    summary[sid] = {
        "values": tot, "distinct": len(hs), "order0_entropy_bits": round(h0, 4),
        "histogram": {str(key(k)): v for k, v in sorted(hs.items(), key=lambda kv: key(kv[0]))},
        "top_value_fraction": round(max(hs.values()) / tot, 6),
    }
    if len(hs) < 3:
        raise SystemExit(f"{sid}: degenerate ({len(hs)} distinct values)")
counts = [r["values"] for r in per_container]
stats = {
    "dataset_id": DATASET_ID, "containers": len(per_container), "samples": len(rows),
    "primary_bytes": total_bytes, "values_per_series": sum(counts),
    "values_per_container_min": min(counts), "values_per_container_median": statistics.median(counts),
    "values_per_container_max": max(counts),
    "records_total": sum(r["records"] for r in per_container),
    "primary_reads_kept": sum(r["kept_reads"] for r in per_container),
    "supplementary_skipped": sum(r["supplementary"] for r in per_container),
    "secondary_skipped": sum(r["secondary"] for r in per_container),
    "dropped_missing_qual": sum(r["dropped_missing_qual"] for r in per_container),
    "decode_seconds": round(time.time() - t_start, 1),
    "series": summary, "per_container": per_container,
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for row in rows:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
print(json.dumps({k: v for k, v in stats.items() if k not in ("per_container",)}, indent=1))
for sid, _, _ in SERIES:
    print(f"series {sid}: sample_count={len(pins)} total_size_bytes={stats['values_per_series']}")
print(f"built_samples={len(rows)} primary_bytes={total_bytes}")
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
