#!/usr/bin/env bash
# Fetch the 330 pinned SONATA spike reports (spikes.h5) and simulation configs
# of Blue Brain SSCx campaign ae0e75e96c from the public AWS Open Data bucket
# s3://openbluebrain (anonymous HTTPS), after re-checking the license record
# and that the live paginated listing still equals files.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openbluebrain_sscx_sonata_sim_spike_times_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL/metadata" "$DL/spikes" "$DL/configs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

BUCKET="https://openbluebrain.s3.amazonaws.com"
LICENSE_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/bluebrain_opendata.yaml"
README_URL="https://raw.githubusercontent.com/BlueBrain/OpenData/main/README.md"

# 1. License evidence (AWS Open Data registry entry and the bucket's documentation README).
curl -fsS --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 120 "$LICENSE_URL" -o "$DL/metadata/bluebrain_opendata.yaml"
curl -fsS --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 120 "$README_URL" -o "$DL/metadata/BlueBrain_OpenData_README.md"
grep -qx 'License: CC-BY-4.0' "$DL/metadata/bluebrain_opendata.yaml" || { echo "ERROR: registry entry no longer states License: CC-BY-4.0" >&2; exit 1; }
grep -q 'arn:aws:s3:::openbluebrain' "$DL/metadata/bluebrain_opendata.yaml" || { echo "ERROR: registry entry does not cover arn:aws:s3:::openbluebrain" >&2; exit 1; }
grep -q 'licensed under CC-BY 4.0' "$DL/metadata/BlueBrain_OpenData_README.md" || { echo "ERROR: OpenData README lost its CC-BY 4.0 statement" >&2; exit 1; }
echo "license evidence OK"

# 2. Live paginated listing of the campaign must reproduce the pins exactly.
# shellcheck source=scripts/listing_lib.sh
. "$RECIPE_DIR/scripts/listing_lib.sh"
fetch_campaign_listing "$DL/metadata/listing"
python3 -I -B "$RECIPE_DIR/scripts/s3_listing.py" check "$DL/metadata/listing" "$RECIPE_DIR/files.tsv"

md5_of() { md5sum "$1" | cut -d' ' -f1; }
size_of() { stat -c %s "$1"; }

fetch_pinned() { # key size md5 dest kind
  local key="$1" size="$2" md5="$3" dest="$4" kind="$5" part
  if [ -f "$dest" ] && [ "$(size_of "$dest")" = "$size" ] && [ "$(md5_of "$dest")" = "$md5" ]; then
    return 0
  fi
  rm -f "$dest"
  mkdir -p "$(dirname "$dest")"
  part="$dest.part"
  if [ -f "$part" ] && [ "$(size_of "$part")" -gt "$size" ]; then rm -f "$part"; fi
  local attempt
  for attempt in 1 2 3; do
    if [ -f "$part" ] && [ "$(size_of "$part")" = "$size" ]; then break; fi
    curl -fL -sS -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 "$BUCKET/$key" -o "$part" || true
  done
  if [ ! -f "$part" ] || [ "$(size_of "$part")" != "$size" ]; then
    echo "ERROR: $key: size $( [ -f "$part" ] && size_of "$part" || echo missing ) != pinned $size" >&2; return 1
  fi
  if [ "$(md5_of "$part")" != "$md5" ]; then
    echo "ERROR: $key: MD5 differs from the pinned ETag; removing partial file" >&2; rm -f "$part"; return 1
  fi
  if [ "$kind" = "h5" ]; then
    if [ "$(head -c 8 "$part" | od -An -tx1 | tr -d ' \n')" != "894844460d0a1a0a" ]; then
      echo "ERROR: $key: missing HDF5 signature" >&2; rm -f "$part"; return 1
    fi
  else
    python3 -I -B -c 'import json,sys; d=json.load(open(sys.argv[1])); r=d["run"]; sys.exit(0 if (r["dt"], float(r["tstop"]), d["target_simulator"]) == (0.025, 6500.0, "CORENEURON") else 1)' "$part" \
      || { echo "ERROR: $key: config is not dt 0.025 / tstop 6500 / CORENEURON" >&2; rm -f "$part"; return 1; }
  fi
  mv "$part" "$dest"
}

# 3. Pinned payloads (330 x spikes.h5 = 347,975,008 bytes; 330 configs = 1,757,726 bytes).
n=0
while IFS=$'\t' read -r sim_id spikes_key spikes_size spikes_md5 config_key config_size config_md5; do
  [ "$sim_id" = "sim_id" ] && continue
  fetch_pinned "$config_key" "$config_size" "$config_md5" "$DL/configs/$sim_id/simulation_config.json" json
  fetch_pinned "$spikes_key" "$spikes_size" "$spikes_md5" "$DL/spikes/$sim_id/spikes.h5" h5
  n=$((n + 1))
  if [ $((n % 25)) -eq 0 ]; then echo "[$(date -Is)] $n simulations fetched"; fi
done < "$RECIPE_DIR/files.tsv"
[ "$n" -eq 330 ] || { echo "ERROR: expected 330 pinned simulations, processed $n" >&2; exit 1; }

echo "[$(date -Is)] download done dataset=$DATASET_ID simulations=$n bytes=$(du -sb "$DL" | cut -f1)"
