#!/usr/bin/env bash
# Fetch the pinned MCS DDR products (one per monthly MROM_2xxx volume) listed in
# sources.tsv: detached DDR.LBL + DDR.TAB, resumable, then structurally validate.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_mro_mcs_ddr_retrieved_temperature_profile_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
JOBS="${JOBS:-4}"
UA="openzl-public-datasets-mro-mcs-ddr/1.0"
EXPECTED_FILES=233
EXPECTED_BYTES=2210429963

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID jobs=$JOBS"

fetch_one() {
  local volume="$1" relpath="$2" filename="$3" size="$4" profiles="$5" sha="${6:-}"
  local dir="$DOWNLOAD_DIR/$volume" base="https://atmos.nmsu.edu/PDS/data/$volume/DATA/$relpath/${filename%.TAB}"
  local tab="$dir/$filename" lbl="$dir/${filename%.TAB}.LBL" attempt have
  mkdir -p "$dir"
  if [[ ! -s "$lbl" ]]; then
    for attempt in 1 2 3 4 5; do
      curl --globoff --fail --silent --show-error --location --retry 10 --retry-all-errors \
        --retry-delay 5 --max-time 120 --max-filesize 100000 --user-agent "$UA" \
        --output "$lbl.part" "$base.LBL" && break
      sleep 10
    done
    [[ -s "$lbl.part" ]] || { echo "FATAL label fetch failed $volume/$filename" >&2; return 1; }
    mv "$lbl.part" "$lbl"
  fi
  if [[ -s "$tab" && "$(stat -c %s "$tab")" = "$size" ]]; then
    echo "cache_hit $volume/$filename bytes=$size"
  else
    rm -f "$tab"
    for attempt in 1 2 3 4 5 6 7 8; do
      have=0; [[ -f "$tab.part" ]] && have="$(stat -c %s "$tab.part")"
      if (( have > size )); then rm -f "$tab.part"; have=0; fi
      (( have == size )) && break
      curl --globoff --fail --silent --show-error --location -C - --retry 10 --retry-all-errors \
        --retry-delay 5 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --output "$tab.part" "$base.TAB" || echo "retry $volume/$filename attempt=$attempt rc=$?"
      have=0; [[ -f "$tab.part" ]] && have="$(stat -c %s "$tab.part")"
      (( have == size )) && break
      sleep 10
    done
    [[ -f "$tab.part" && "$(stat -c %s "$tab.part")" = "$size" ]] || {
      echo "FATAL size mismatch $volume/$filename expected=$size" >&2; return 1; }
    mv "$tab.part" "$tab"
    echo "fetched $volume/$filename bytes=$size"
  fi
  python3 -I "$RECIPE_DIR/scripts/mcs_ddr.py" check-download --tab "$tab" --lbl "$lbl" \
    --size "$size" --profiles "$profiles" --sha256 "$sha" || {
    echo "FATAL invalid payload $volume/$filename; removing" >&2; rm -f "$tab"; return 1; }
}
fetch_line() {
  local volume relpath filename size profiles sha
  IFS=$'\t' read -r volume relpath filename size profiles sha <<< "$1"
  fetch_one "$volume" "$relpath" "$filename" "$size" "$profiles" "$sha"
}
export -f fetch_one fetch_line
export DOWNLOAD_DIR RECIPE_DIR UA

# sources.tsv columns: volume path filename size_bytes profiles creation start stop url [sha256]
awk -F'\t' 'NR>1 && NF>=9 {print $1"\t"$2"\t"$3"\t"$4"\t"$5"\t"$10}' "$RECIPE_DIR/sources.tsv" \
  | xargs -P "$JOBS" -d '\n' -n 1 bash -c 'fetch_line "$1"' _

files=0; bytes=0
while IFS=$'\t' read -r volume relpath filename size rest; do
  [[ "$volume" == "volume" ]] && continue
  f="$DOWNLOAD_DIR/$volume/$filename"
  [[ -s "$f" && "$(stat -c %s "$f")" = "$size" ]] || { echo "FATAL missing $f" >&2; exit 1; }
  files=$((files + 1)); bytes=$((bytes + size))
done < "$RECIPE_DIR/sources.tsv"
[[ "$files" = "$EXPECTED_FILES" && "$bytes" = "$EXPECTED_BYTES" ]] || {
  echo "FATAL unexpected totals files=$files bytes=$bytes" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$files bytes=$bytes"
