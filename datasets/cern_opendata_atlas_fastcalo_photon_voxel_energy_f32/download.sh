#!/usr/bin/env bash
# Range-fetch only the HDF5 metadata and the compressed chunks of row block 0
# (showers 0..15831) of the five energy_layer_* datasets and incident_energy
# from CERN Open Data record 93941, regular_dataset_full_val.hdf5 (9.1 GB, never
# fetched whole). About 36 MB in total.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cern_opendata_atlas_fastcalo_photon_voxel_energy_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
NODE_DIR="$DOWNLOAD_DIR/nodes"
RANGE_DIR="$DOWNLOAD_DIR/ranges"
RECORD_URL="https://opendata.cern.ch/api/records/93941"
# opendata.cern.ch/eos/... serves HTTP Range (206); eospublic.cern.ch is not used.
URL="https://opendata.cern.ch/eos/opendata/atlas/software-2025/voxelization_3761/regular_dataset_full_val.hdf5"
TOTAL_BYTES=9098336249
UA="openzl-public-datasets-atlas-fastcalo/1.0"
PY="python3 -I $RECIPE_DIR/scripts/fastcalo_hdf5.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR" "$NODE_DIR" "$RANGE_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ ! -s "$DOWNLOAD_DIR/record.json" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
    --output "$DOWNLOAD_DIR/record.json.part" "$RECORD_URL"
  mv "$DOWNLOAD_DIR/record.json.part" "$DOWNLOAD_DIR/record.json"
fi
python3 -I - "$DOWNLOAD_DIR/record.json" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))["metadata"]
files = {f["key"]: f for f in m.get("files", m.get("_files", []))}
f = files.get("regular_dataset_full_val.hdf5")
assert str(m["recid"]) == "93941" and m["doi"] == "10.7483/OPENDATA.ATLAS.8CT0.8CWA", "record identity"
assert m["type"]["primary"] == "Dataset", "record type"
assert f and int(f["size"]) == 9098336249 and f["checksum"] == "adler32:e51b16d7", "file size/checksum"
print("record_ok recid=93941 file=regular_dataset_full_val.hdf5 size=9098336249 checksum=adler32:e51b16d7")
PY

# fetch_range START END OUTPUT: exact byte range, Content-Range and size checked.
fetch_range() {
  local start="$1" end="$2" output="$3"
  local expected=$((end - start + 1))
  if [ -s "$output" ] && [ "$(stat -c %s "$output")" = "$expected" ]; then
    return
  fi
  rm -f "$output.part" "$output.hdr"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize "$((expected + 1))" \
    --user-agent "$UA" --range "$start-$end" --dump-header "$output.hdr" \
    --output "$output.part" "$URL"
  python3 -I - "$output.hdr" "$output.part" "$start" "$end" "$TOTAL_BYTES" <<'PY'
import re, sys
from pathlib import Path
hdr, part = Path(sys.argv[1]), Path(sys.argv[2])
start, end, total = map(int, sys.argv[3:])
found = re.findall(r"^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", hdr.read_text("iso-8859-1"), re.I | re.M)
if not found or tuple(map(int, found[-1])) != (start, end, total):
    raise SystemExit(f"bad or missing Content-Range for {start}-{end}: {found[-1:]}")
if part.stat().st_size != end - start + 1:
    raise SystemExit(f"range size mismatch for {start}-{end}")
PY
  rm -f "$output.hdr"
  mv "$output.part" "$output"
  echo "range_ok start=$start end=$end bytes=$expected"
}

# Metadata walk: superblock -> root symbol table -> object headers -> chunk B-trees.
fetch_range 0 4095 "$NODE_DIR/node_0.bin"
planned=0
for round in $(seq 1 16); do
  set +e
  $PY plan --download-dir "$DOWNLOAD_DIR"
  status=$?
  set -e
  if [ "$status" = 0 ]; then planned=1; break; fi
  [ "$status" = 3 ] || exit "$status"
  while IFS=$'\t' read -r address length; do
    [ "$address" = "address" ] && continue
    [ -n "$address" ] || continue
    fetch_range "$address" "$((address + length - 1))" "$NODE_DIR/node_$address.bin"
  done < "$DOWNLOAD_DIR/node_requests.tsv"
done
[ "$planned" = 1 ] || { echo "metadata walk did not converge" >&2; exit 1; }

if [ "${PLAN_ONLY:-0}" = 1 ]; then
  echo "PLAN_ONLY=1: stopping before chunk ranges"
  exit 0
fi

while IFS=$'\t' read -r range_id start end length; do
  [ "$range_id" = "range_id" ] && continue
  [ -n "$range_id" ] || continue
  fetch_range "$start" "$end" "$RANGE_DIR/$range_id.bin"
done < "$DOWNLOAD_DIR/data_ranges.tsv"

# Semantic check: every planned chunk must inflate to its exact decoded size.
$PY inventory --download-dir "$DOWNLOAD_DIR"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
