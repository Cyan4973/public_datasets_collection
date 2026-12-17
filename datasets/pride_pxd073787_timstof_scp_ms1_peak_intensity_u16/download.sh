#!/usr/bin/env bash
# Stream the 16 pinned PXD073787 timsTOF SCP .d.zip runs over plain http and
# keep only analysis.tdf plus the verbatim compressed blobs of 256 MS1 frames
# per run (evenly spaced in retention time).  The zips are never stored:
# ~4.33 GB is transferred, ~1.8 GB is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pride_pxd073787_timstof_scp_ms1_peak_intensity_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PROJECT_URL="https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD073787"
FILES_URL="https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD073787/files?pageSize=100&page=0"
# HTTPS to ftp.pride.ebi.ac.uk is refused by the proxy used in this
# environment; plain http (with 206 range support) works.
BASE_URL="http://ftp.pride.ebi.ac.uk/pride/data/archive/2026/06/PXD073787/"
UA="openzl-public-datasets-pride-timstof/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -c 'import compression.zstd, sqlite3' || {
  echo "FATAL: python3 >= 3.14 with compression.zstd and sqlite3 is required" >&2
  exit 1
}

for pair in "project.json|$PROJECT_URL" "files.json|$FILES_URL"; do
  name="${pair%%|*}"
  url="${pair#*|}"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
    --header "Accept: application/json" --output "$DOWNLOAD_DIR/$name.part" "$url"
  mv "$DOWNLOAD_DIR/$name.part" "$DOWNLOAD_DIR/$name"
done

python3 -I - "$DOWNLOAD_DIR/project.json" "$DOWNLOAD_DIR/files.json" "$RECIPE_DIR/scripts/runs.tsv" <<'PY'
import csv
import json
import sys

project = json.load(open(sys.argv[1], encoding="utf-8"))
files = json.load(open(sys.argv[2], encoding="utf-8"))
if project.get("accession") != "PXD073787":
    raise SystemExit(f"unexpected accession {project.get('accession')!r}")
lic = str(project.get("license", ""))
if "CC0" not in lic and "Public Domain" not in lic:
    raise SystemExit(f"license changed: {lic!r}")
instruments = " ".join(str(i.get("name", "")) for i in project.get("instruments", []))
if "timsTOF SCP" not in instruments:
    raise SystemExit(f"instrument changed: {instruments!r}")
sizes = {f.get("fileName"): int(f.get("fileSizeBytes") or -1) for f in files}
with open(sys.argv[3], newline="") as fh:
    runs = list(csv.DictReader(fh, delimiter="\t"))
if len(runs) != 16:
    raise SystemExit("runs.tsv must list 16 runs")
raw_zips = sorted(n for n in sizes if n and n.endswith(".d.zip"))
if raw_zips != sorted(r["run_zip"] for r in runs):
    raise SystemExit(f"PRIDE RAW file list differs from runs.tsv: {raw_zips}")
for run in runs:
    if sizes.get(run["run_zip"]) != int(run["zip_bytes"]):
        raise SystemExit(f"{run['run_zip']}: PRIDE size {sizes.get(run['run_zip'])} != pinned {run['zip_bytes']}")
print(f"metadata_validation=ok accession=PXD073787 license={lic!r} instrument={instruments!r} runs={len(runs)}")
PY

# Liveness: one-byte range GET must return 206 over http.
code="$(curl --silent --show-error --location --max-time 60 --range 0-0 --user-agent "$UA" \
  --output /dev/null --write-out '%{http_code}' "${BASE_URL}250630_MClassChip_Nigeria_A1-1_20ng_01_1_1_7571.d.zip")"
if [ "$code" != "206" ]; then
  echo "FATAL: liveness range GET returned HTTP $code (expected 206)" >&2
  exit 1
fi
echo "liveness=ok http_code=206"

python3 -I "$RECIPE_DIR/scripts/tdf_intensity.py"
python3 -I "$RECIPE_DIR/scripts/fetch_run.py" --runs "$RECIPE_DIR/scripts/runs.tsv" --out "$DOWNLOAD_DIR"

kept="$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID kept_bytes=$kept"
