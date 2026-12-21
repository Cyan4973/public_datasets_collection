#!/usr/bin/env bash
# Download the 36 pinned legacy CMORPH 8 km / 30 min hourly files (one per
# available day, rotating UTC hour; see sources.tsv) from the frozen CPC
# location ftp.cpc.ncep.noaa.gov/precip/global_CMORPH/30min_8km/, plus the
# GrADS control file and the CPC termination notice that document the format.
#
# Every file must match its pinned size and SHA-256 (sources.tsv, itself
# pinned by SHA-256 in scripts/cmorph.py).  Each .Z is then decompressed with
# `gzip -dc` and must be exactly 6 * 4948 * 1649 bytes, with blocks 1/4
# looking like 'time' codes, blocks 2/5 like 'satid' codes, and blocks 0/3
# passing the cmorph field policy (undefined 255 <= 5%, rain present, ...).
# Anything missing or mismatching is fatal.  Anonymous HTTPS only; ~38.8 MB.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_cpc_cmorph_8km_30min_precip_rate_codes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/cmorph.py"
SOURCES="$RECIPE_DIR/sources.tsv"
BASE_URL="https://ftp.cpc.ncep.noaa.gov/precip/global_CMORPH"
UA="openzl-public-datasets-cmorph/1.0"
EXPECTED=36

mkdir -p "$DOWNLOAD_DIR/files" "$DOWNLOAD_DIR/aux" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$PY" selftest

# fetch URL OUT SIZE SHA256 (SIZE/SHA256 may be empty for the aux files,
# which are checked by check-aux afterwards)
fetch() {
  local url="$1" out="$2" size="$3" sha="$4" try
  if [ -f "$out" ] && { [ -z "$size" ] || [ "$(stat -c %s "$out")" = "$size" ]; } && \
     { [ -z "$sha" ] || [ "$(sha256sum "$out" | cut -d' ' -f1)" = "$sha" ]; }; then
    return 0
  fi
  rm -f "$out"
  for try in 1 2 3 4; do
    if curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" "$url"; then
      if { [ -z "$size" ] || [ "$(stat -c %s "$out.part")" = "$size" ]; } && \
         { [ -z "$sha" ] || [ "$(sha256sum "$out.part" | cut -d' ' -f1)" = "$sha" ]; }; then
        mv "$out.part" "$out"
        return 0
      fi
      echo "size/sha256 mismatch for $url (attempt $try); discarding"
      rm -f "$out.part"
    else
      echo "transfer of $url failed (attempt $try); will resume"
    fi
    sleep 10
  done
  echo "FATAL: could not fetch a valid copy of $url" >&2
  exit 1
}

fetch "$BASE_URL/CMORPH_8km-30-minute.ctl" "$DOWNLOAD_DIR/aux/CMORPH_8km-30-minute.ctl" 465 \
  1750ccd77f2ea723af186cde93405fedf6beb059f79fe1f2159455ed84c77650
fetch "$BASE_URL/NOTICE-OF-TEMINATION-OF-THESE-CMORPH-DATA-LOCATIONS" \
  "$DOWNLOAD_DIR/aux/NOTICE-OF-TEMINATION-OF-THESE-CMORPH-DATA-LOCATIONS" 1316 \
  1a72516ee1975d5e1215796cd0d8411b450947a3e74cc9f0e0dbec7320072419
python3 -I "$PY" check-aux --dir "$DOWNLOAD_DIR/aux"

python3 -I "$PY" list --sources "$SOURCES" >"$LOG_DIR/pinned_files.tsv"
count=0
while IFS=$'\t' read -r stamp filename size sha; do
  out="$DOWNLOAD_DIR/files/$filename"
  fetch "$BASE_URL/30min_8km/$filename" "$out" "$size" "$sha"
  python3 -I "$PY" check-file --file "$out" --stamp "$stamp"
  count=$((count + 1))
done <"$LOG_DIR/pinned_files.tsv"

if [ "$count" != "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED files, validated $count" >&2
  exit 1
fi
present="$(find "$DOWNLOAD_DIR/files" -maxdepth 1 -name 'CMORPH_8KM-30MIN_*.Z' | wc -l)"
if [ "$present" != "$EXPECTED" ]; then
  echo "FATAL: $present .Z files present in $DOWNLOAD_DIR/files, expected $EXPECTED" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
