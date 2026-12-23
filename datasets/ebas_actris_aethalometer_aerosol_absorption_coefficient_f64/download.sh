#!/usr/bin/env bash
# Fetch, for each of the 16 EBAS DOI AE31 Level-2 files pinned in files.tsv:
#   - the OPeNDAP .dds/.das metadata (license, instrument, model, statistic, level, shape checks)
#   - the wavelength coordinate (.dods?<wl_dim>; exact 880.0 at the pinned index k880)
#   - the native Float64 amean row at 880 nm (.dods?V.V[k:1:k][0:1:T-1], one request per file)
#   - the ASCII rendering of the strided probe slice (independent decode cross-check)
# then compare a pinned probe-slice SHA-256 (drift guard).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ebas_actris_aethalometer_aerosol_absorption_coefficient_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DODS_BASE="https://thredds.nilu.no/thredds/dodsC"
VAR="v_aerosol_absorption_coefficient_amean"
UA="openzl-public-datasets-ebas-aethalometer/1.0"
HELPER="$RECIPE_DIR/scripts/ebas_aeth.py"
EXPECTED_FILES=16

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch() {
  # fetch <url> <dest>; whole-response retry (DAP output is generated on the fly,
  # <= ~0.9 MB per request, so it cannot resume), stall-based abort, atomic rename. Serial.
  local url="$1" dest="$2"
  rm -f "$dest.part"
  curl --fail --silent --show-error --location --globoff \
    --retry 8 --retry-delay 10 --retry-all-errors \
    --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
    --max-filesize 12000000 --user-agent "$UA" \
    --output "$dest.part" "$url"
  mv "$dest.part" "$dest"
}

# fetch_checked <url> <dest> <validator args...>: fetch if absent, validate,
# refetch up to 3 times on a semantically invalid payload.
fetch_checked() {
  local url="$1" dest="$2"; shift 2
  local attempt
  for attempt in 1 2 3; do
    if [ ! -s "$dest" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
      fetch "$url" "$dest"
      requests=$((requests + 1))
    fi
    if python3 "$HELPER" "$@"; then
      return 0
    fi
    echo "invalid payload $dest (attempt $attempt); refetching" >&2
    rm -f "$dest"
  done
  echo "FATAL: could not obtain a valid payload for $url" >&2
  exit 1
}

jget() { python3 -c 'import json,sys; print(json.loads(sys.argv[1])[sys.argv[2]])' "$1" "$2"; }

files=0
requests=0
python3 "$HELPER" plan "$RECIPE_DIR/files.tsv" > "$LOG_DIR/plan.tsv"
while IFS=$'\t' read -r kind doi url_path name row <&3; do
  dir="$DOWNLOAD_DIR/$doi"
  mkdir -p "$dir"
  base="$DODS_BASE/$url_path"
  case "$kind" in
    meta)
      for ext in dds das; do
        if [ ! -s "$dir/$doi.$ext" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
          fetch "$base.$ext" "$dir/$doi.$ext"
          requests=$((requests + 1))
        fi
      done
      if ! python3 "$HELPER" check-meta "$dir/$doi.dds" "$dir/$doi.das" "$row"; then
        rm -f "$dir/$doi.dds" "$dir/$doi.das"
        echo "FATAL: metadata validation failed for $doi" >&2
        exit 1
      fi
      ;;
    wl)
      fetch_checked "$base.dods?$(jget "$row" wl_dim)" "$dir/$name" check-wl "$dir/$name" "$row"
      ;;
    row)
      k="$(jget "$row" k880)"; tmax="$(( $(jget "$row" n_time) - 1 ))"
      fetch_checked "$base.dods?$VAR.$VAR%5B$k:1:$k%5D%5B0:1:$tmax%5D" "$dir/$name" \
        check-row "$dir/$name" "$row"
      ;;
    ascii)
      k="$(jget "$row" k880)"; tmax="$(( $(jget "$row" n_time) - 1 ))"; s="$(jget "$row" probe_time_stride)"
      if [ ! -s "$dir/$name" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
        fetch "$base.ascii?$VAR.$VAR%5B$k:1:$k%5D%5B0:$s:$tmax%5D" "$dir/$name"
        requests=$((requests + 1))
      fi
      if ! grep -q "^$VAR\[1\]\[" "$dir/$name"; then
        rm -f "$dir/$name"
        echo "FATAL: ASCII cross-check response for $doi is malformed" >&2
        exit 1
      fi
      ;;
    file)
      if ! python3 "$HELPER" check-file "$dir" "$row"; then
        echo "FATAL: $doi content differs from the pinned probe slice (upstream drift?)" >&2
        exit 1
      fi
      files=$((files + 1))
      ;;
    *)
      echo "FATAL: unknown plan entry $kind" >&2
      exit 1
      ;;
  esac
done 3< "$LOG_DIR/plan.tsv"

if [ "$files" != "$EXPECTED_FILES" ]; then
  echo "FATAL: expected $EXPECTED_FILES files, validated $files" >&2
  exit 1
fi
echo "validated_files=$files new_requests=$requests bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
