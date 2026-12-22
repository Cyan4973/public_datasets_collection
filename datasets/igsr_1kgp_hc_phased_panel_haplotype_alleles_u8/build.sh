#!/usr/bin/env bash
# Decode the downloaded 1kGP high-coverage phased-panel window ranges and emit
# one uint8 vector per complete biallelic site record: the phased allele index
# (0 = REF, 1 = ALT) of all 6,404 haplotypes of the 3,202 samples, in #CHROM
# sample order with both haplotypes of a sample adjacent (GT 'a|b' -> a, b).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="igsr_1kgp_hc_phased_panel_haplotype_alleles_u8"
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
import hc_phased as P  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = "haplotype_allele_u8"
NRK = "vcf_biallelic_site_record_phased_haplotype_alleles"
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
    data = hdr.read_bytes()
    if hashlib.sha256(data).hexdigest() != c["header_range_sha256"]:
        raise SystemExit(f"{hdr.name}: sha256 does not match chromosomes.tsv pin")
    P.check_header(data, c["chrom"])
print(f"headers_ok autosomes=22 sample_columns={P.N_SAMPLES} column_order_sha256={P.CHROM_LINE_SHA256}")

# clear the whole samples/<id>/ tree so a renamed series leaves no stale dir
for d in (out_dir.parent, index_dir, filt_dir):
    if d.exists():
        shutil.rmtree(d)
for d in (out_dir, index_dir, filt_dir):
    d.mkdir(parents=True)

rows: list[dict] = []
ones_total = 0
values_total = 0
skips: collections.Counter = collections.Counter()
ac_bins: collections.Counter = collections.Counter()
symbolic = 0
per_window = []
total_bytes = 0
N_HAP = 2 * P.N_SAMPLES

for w in windows:
    chrom, k = w["chrom"], w["k"]
    rng = dl / "ranges" / f"{chrom}_k{k}_{w['block_offset']}.bgzf"
    data = rng.read_bytes()
    if len(data) != int(w["range_bytes"]):
        raise SystemExit(f"{rng.name}: size {len(data)} != {w['range_bytes']}")
    sha = hashlib.sha256(data).hexdigest()
    if w["sha256"] != sha:
        raise SystemExit(f"{rng.name}: sha256 does not match windows.tsv pin")
    if P.bgzf_bsize(data, 0) is None:
        raise SystemExit(f"{rng.name}: range does not start on a BGZF block")
    lines = P.window_lines(data)
    if len(lines) != int(w["complete_records"]):
        raise SystemExit(f"{rng.name}: {len(lines)} complete records != pinned {w['complete_records']}")
    first_pos = int(lines[0].split(b"\t", 2)[1])
    if first_pos != int(w["first_pos"]):
        raise SystemExit(f"{rng.name}: first record pos {first_pos} != pinned {w['first_pos']}")
    emitted = 0
    prev_pos = 0
    pos_lo = pos_hi = None
    wskips: collections.Counter = collections.Counter()
    for li, line in enumerate(lines):
        meta, hap, skip = P.parse_record(line, chrom)
        if meta["pos"] < prev_pos:
            raise SystemExit(f"{rng.name}: positions not sorted at line {li}")
        prev_pos = meta["pos"]
        if skip:
            skips[skip] += 1
            wskips[skip] += 1
            continue
        if len(hap) != N_HAP:
            raise SystemExit(f"{rng.name}: line {li} has {len(hap)} haplotypes")
        ac = meta["ac"]
        ones_total += ac
        values_total += N_HAP
        symbolic += meta["alt_symbolic"]
        ac_bins["1-9" if ac < 10 else "10-99" if ac < 100 else "100-999" if ac < 1000 else ">=1000"] += 1
        name = f"{chrom}_k{k}_l{li:04d}_pos{meta['pos']}.u8"
        path = out_dir / name
        path.write_bytes(hap)
        total_bytes += len(hap)
        if total_bytes > MAX_PRIMARY_BYTES:
            raise SystemExit("primary output would exceed 1,000,000,000 bytes")
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": path.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(hap),
            "value_count": len(hap),
            "natural_record_kind": NRK,
            "sample_geometry": "haplotype_vector",
            "sample_rank": 1,
            "sample_axes": ["haplotype"],
            "chrom": chrom,
            "pos": meta["pos"],
            "window_k": int(k),
            "range_line": li,
            "ref_len": meta["ref_len"],
            "alt_len": meta["alt_len"],
            "alt_symbolic": meta["alt_symbolic"],
            "alt_allele_count": ac,
            "min": min(hap),
            "max": max(hap),
            "sha256": hashlib.sha256(hap).hexdigest(),
        })
        emitted += 1
        pos_lo = meta["pos"] if pos_lo is None else pos_lo
        pos_hi = meta["pos"]
    if emitted != int(w["kept_records"]):
        raise SystemExit(f"{rng.name}: emitted {emitted} != pinned kept_records {w['kept_records']}")
    per_window.append({"range": rng.name, "chrom": chrom, "k": int(k), "block_offset": int(w["block_offset"]),
                       "complete_records": len(lines), "emitted": emitted, "skipped": dict(wskips),
                       "pos_first": pos_lo, "pos_last": pos_hi, "sha256": sha})
    print(f"window {rng.name}: complete_records={len(lines)} emitted={emitted} "
          f"skipped={dict(wskips)} pos={pos_lo}-{pos_hi}")

if not rows:
    raise SystemExit("no samples emitted")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")

agg = hashlib.sha256()
for r in rows:
    agg.update(bytes.fromhex(r["sha256"]))
distinct_rows = len({r["sha256"] for r in rows})
stats = {
    "dataset_id": DATASET_ID,
    "sample_count": len(rows),
    "total_size_bytes": total_bytes,
    "value_count": values_total,
    "median_sample_values": statistics.median(r["value_count"] for r in rows),
    "share_zero": round(1 - ones_total / values_total, 6),
    "share_one": round(ones_total / values_total, 6),
    "median_alt_allele_count": statistics.median(r["alt_allele_count"] for r in rows),
    "alt_allele_count_bins": dict(ac_bins),
    "symbolic_alt_records": symbolic,
    "distinct_sample_payloads": distinct_rows,
    "skipped_records": dict(skips),
    "windows": per_window,
    "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
}
(filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
print(json.dumps({k: v for k, v in stats.items() if k != "windows"}, indent=1))
PY
echo "[$(date -Is)] build done dataset=$DATASET_ID"
