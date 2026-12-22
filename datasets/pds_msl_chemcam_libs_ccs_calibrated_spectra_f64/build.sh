#!/usr/bin/env bash
# Build: parse each pinned ChemCam CCS product from local downloads and emit
# its shot1..shotN columns (not wave, median, mean) as one shot-major
# little-endian float64 sample [shot, 6144 channels] per observation point.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="pds_msl_chemcam_libs_ccs_calibrated_spectra_f64"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start candidate=$CANDIDATE_ID"

python3 -I - "$DATA_DIR" "$RECIPE_DIR" <<'PY'
import csv, hashlib, json, shutil, sys
from pathlib import Path
data_dir, recipe_dir = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(recipe_dir / "scripts"))
import ccs

DID, SID = ccs.DATASET_ID, ccs.SERIES_ID
ddir = data_dir / "downloads" / DID
sdir = data_dir / "samples" / DID / SID
idir = data_dir / "index" / DID
fdir = data_dir / "filtered" / DID
inv = json.loads((ddir / "download_inventory.json").read_text(encoding="utf-8"))
rows = list(csv.DictReader(open(recipe_dir / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t"))
if inv["sources_sha256"] != hashlib.sha256((recipe_dir / "sources.tsv").read_bytes()).hexdigest():
    raise SystemExit("download_inventory.json was produced from a different sources.tsv; re-run download.sh")
inv_sha = {r["csv_filename"]: r["sha256"] for r in inv["records"]}

for d in (sdir, idir, fdir):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)

index, per_version = [], {}
total_bytes = total_values = 0
for r in rows:
    name = r["csv_filename"]
    raw = (ddir / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != inv_sha.get(name):
        raise SystemExit(f"{name}: local file differs from the validated download")
    p = ccs.parse_csv(raw)
    h = p["header"]
    why = ccs.policy_reason(h)
    if why:
        raise SystemExit(f"{name}: outside pinned product family ({why})")
    if p["nshots"] != int(r["nshots"]):
        raise SystemExit(f"{name}: NSHOTS disagrees with sources.tsv")
    vals = p["values"]
    n = len(vals)
    if n != p["nshots"] * ccs.CHANNELS:
        raise SystemExit(f"{name}: value count {n}")
    distinct = len(set(vals))
    vmin, vmax = min(vals), max(vals)
    if vmin == vmax or distinct < 1000:
        raise SystemExit(f"{name}: degenerate spectrum stack (distinct={distinct})")
    payload = ccs.values_le_bytes(vals)
    rel = Path("samples") / DID / SID / f"{int(r['ordinal']):04d}_{name[:-4]}.bin"
    (data_dir / rel).write_bytes(payload)
    zeros = sum(1 for v in vals if v == 0.0)
    neg = sum(1 for v in vals if v < 0.0)
    index.append({
        "dataset_id": DID, "series_id": SID, "sample_path": rel.as_posix(),
        "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
        "element_size_bytes": 8, "sample_size_bytes": len(payload), "value_count": n,
        "shape": [p["nshots"], ccs.CHANNELS], "axes": ["laser_shot", "wavelength_channel"],
        "source_product": name[:-4].upper(), "source_url": r["csv_url"], "source_md5": r["md5"],
        "sol": int(r["sol"]), "target": r["target"], "distt_mm": float(h["DISTT"]),
        "ccops_version": h["SOFTWARE_VERSION_ID"], "nshots": p["nshots"],
        "min": vmin, "max": vmax, "distinct_values": distinct, "zero_count": zeros, "negative_count": neg,
        "sha256": hashlib.sha256(payload).hexdigest(),
    })
    total_bytes += len(payload)
    total_values += n
    per_version[h["SOFTWARE_VERSION_ID"]] = per_version.get(h["SOFTWARE_VERSION_ID"], 0) + 1
    print(f"sample {r['ordinal']} {name} shots={p['nshots']} values={n}")

with open(idir / "samples.jsonl", "w", encoding="utf-8") as fh:
    for row in index:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
summary = {"dataset_id": DID, "series_id": SID, "samples": len(index), "total_size_bytes": total_bytes,
           "total_values": total_values, "dropped": [], "ccops_versions": per_version,
           "nshots": {str(k): sum(1 for x in index if x["nshots"] == k) for k in sorted({x["nshots"] for x in index})},
           "sol_range": [min(x["sol"] for x in index), max(x["sol"] for x in index)]}
(fdir / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
print(json.dumps(summary, sort_keys=True))
PY

echo "[$(date -Is)] build done candidate=$CANDIDATE_ID"
