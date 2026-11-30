#!/usr/bin/env bash
# Fetch, for every pinned WA radiometric line file (files.tsv), the OPeNDAP
# .das (licence, NASVD keyword, actual_range) and the DAP2 binary projections
# of the Float32 'uranium' and 'potassium' variables, plus the WA licence.txt.
# Every payload is validated semantically before it is accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nci_ga_wa_radiometric_line_eu_k_f32"
BASE="https://thredds.nci.org.au/thredds"
TREE="iv65/Geoscience_Australia_Geophysics_Reference_Data_Collection/airborne_geophysics/WA"
FILES="$RECIPE_DIR/files.tsv"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-nci-wa-radiometric/1.0"
PY="python3 -I $RECIPE_DIR/scripts/wa_rad.py --recipe $RECIPE_DIR"
EXPECTED_FILES="$(tail -n +2 "$FILES" | grep -c .)"

mkdir -p "$DL/das" "$DL/dods" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID files=$EXPECTED_FILES"

fetch() {
  # fetch <url> <dest>: stall-bounded (no hard max-time); -g keeps ?var literal.
  # OPeNDAP responses are generated on the fly (largest ~24 MB), so they are
  # refetched whole instead of range-resumed.
  local url="$1" dest="$2"
  rm -f "$dest.part"
  curl -g --fail --silent --show-error --location \
    --retry 10 --retry-delay 10 --retry-all-errors \
    --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$dest.part" "$url" || return 1
  mv "$dest.part" "$dest"
}

# Collection-level licence text (WA tree, not the GA tree).
lic="$DL/licence.txt"
if [ ! -s "$lic" ]; then
  fetch "$BASE/fileServer/$TREE/licence.txt" "$lic"
fi
grep -q "Creative Commons Attribution 4.0 International License" "$lic" \
  && grep -q "State of Western Australia" "$lic" \
  || { echo "FATAL: WA licence.txt does not state CC BY 4.0 / State of WA" >&2; exit 1; }

i=0
total=0
while IFS=$'\t' read -r -u 3 survey file year points rest; do
  [ "$survey" = "survey" ] && continue
  i=$((i + 1))
  stem="${file%.nc}"
  url="$BASE/dodsC/$TREE/line/$survey/$file"

  das="$DL/das/$file.das"
  if [ ! -s "$das" ] || ! $PY check-das "$das" "$file" >/dev/null 2>&1; then
    rm -f "$das"
    fetch "$url.das" "$das"
  fi
  $PY check-das "$das" "$file" >/dev/null || { echo "FATAL: invalid .das for $file" >&2; exit 1; }

  for var in uranium potassium; do
    dest="$DL/dods/$stem.$var.dods"
    want=$((4 * points + 8))
    ok=0
    for attempt in 1 2 3 4 5; do
      if [ -s "$dest" ]; then
        rc=0
        msg="$($PY check-dods "$dest" "$file" "$var" 2>&1)" || rc=$?
        if [ "$rc" = 0 ]; then ok=1; break; fi
        if [ "$rc" = 3 ]; then echo "FATAL: $msg" >&2; exit 1; fi
        echo "refetch $stem.$var attempt=$attempt ($msg)"
        rm -f "$dest"
      fi
      [ "$attempt" = 5 ] && break
      fetch "$url.dods?$var" "$dest" || { echo "fetch failed $stem.$var attempt=$attempt"; rm -f "$dest.part"; sleep $((attempt * 30)); }
    done
    if [ "$ok" != 1 ]; then
      echo "FATAL: could not obtain a valid $var projection for $file" >&2
      exit 1
    fi
    sz="$(wc -c < "$dest" | tr -d ' ')"
    total=$((total + sz))
    echo "[$i/$EXPECTED_FILES] $survey $stem $msg bytes=$sz payload>=$want"
  done
done 3< "$FILES"

if [ "$i" != "$EXPECTED_FILES" ]; then
  echo "FATAL: processed $i files, expected $EXPECTED_FILES" >&2
  exit 1
fi
echo "files_ok=$i dods_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
