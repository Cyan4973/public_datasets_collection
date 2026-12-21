#!/usr/bin/env bash
# Download the 48 pinned S-BIAD1636 donor-channel PTU photon streams (whole
# files, 1,308,423,184 bytes) plus the study JSON and the file list used to
# validate the license and re-derive the selection.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="bia_sbiad1636_hydraharp_tcspc_photon_microtime_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/scripts/selection.tsv"
CHECKS="$RECIPE_DIR/scripts/fetch_checks.py"
DISCOVER="$RECIPE_DIR/scripts/discover_selection.py"
BASE="https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/636/S-BIAD1636"
UA="openzl-public-datasets-bia-ptu/1.0"

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/ptu" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Small metadata objects (EBI FTP-over-HTTPS intermittently answers proxy 503
# on CONNECT, empty replies or truncated bodies): bounded, retried.
small_get() {
  local url="$1" out="$2" maxsize="$3"
  local attempt
  for attempt in 1 2 3 4 5 6; do
    if curl --fail --silent --show-error --location --user-agent "$UA" \
        --retry 10 --retry-delay 5 --retry-all-errors --max-time 600 \
        --max-filesize "$maxsize" --output "$out.part" "$url"; then
      mv "$out.part" "$out"
      return 0
    fi
    echo "retry small_get attempt=$attempt url=$url"
    sleep $((attempt * 10))
  done
  echo "FATAL: could not fetch $url" >&2
  return 1
}

small_get "$BASE/S-BIAD1636.json" "$DOWNLOAD_DIR/meta/S-BIAD1636.json" 5000000
python3 -I "$CHECKS" study "$DOWNLOAD_DIR/meta/S-BIAD1636.json"
small_get "$BASE/Files/Study_component_1_file_list_final_2.json" \
  "$DOWNLOAD_DIR/meta/Study_component_1_file_list_final_2.json" 20000000
python3 -I "$CHECKS" filelist "$DOWNLOAD_DIR/meta/Study_component_1_file_list_final_2.json" \
  "$SELECTION" "$DISCOVER"

declare -i n_done=0 n_total=0 bytes_done=0
SUMS="$DOWNLOAD_DIR/ptu_sha256.tsv"
: > "$SUMS.part"
while IFS=$'\t' read -r -u 3 session name relpath size sha; do
  case "$session" in ''|'#'*|session) continue ;; esac
  n_total+=1
  out="$DOWNLOAD_DIR/ptu/${session%.sptw}__$name"
  url="$BASE/Files/$relpath"
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "cache_hit $out"
  else
    part="$out.part"
    if [ -e "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
    ok=0
    for attempt in 1 2 3 4 5 6 7 8; do
      if curl --fail --silent --show-error --location --user-agent "$UA" \
          --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --output "$part" "$url" \
        && [ "$(stat -c %s "$part")" = "$size" ]; then
        ok=1
        break
      fi
      have=$(stat -c %s "$part" 2>/dev/null || echo 0)
      echo "retry $name attempt=$attempt have=$have/$size"
      if [ "$have" -gt "$size" ]; then rm -f "$part"; fi
      sleep $((attempt * 10))
    done
    if [ "$ok" != 1 ]; then
      echo "FATAL: could not fetch $url" >&2
      exit 1
    fi
    mv "$part" "$out"
  fi
  # Semantic validation: PQTTTR magic, HydraHarp V2 T3 records, 1 ps
  # resolution, 32 MHz sync, 256x256 scan, channel-0 routing (module 2,
  # offset 320 ps), header + 4*NumberOfRecords == pinned file size.
  if ! python3 -I "$CHECKS" ptu "$out" "$size"; then
    rm -f "$out"
    echo "FATAL: invalid PTU payload $relpath (removed)" >&2
    exit 1
  fi
  actual="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$sha" != "-" ] && [ "$sha" != "$actual" ]; then
    rm -f "$out"
    echo "FATAL: SHA-256 mismatch for $relpath: $actual != $sha" >&2
    exit 1
  fi
  printf '%s\t%s\t%s\n' "$relpath" "$size" "$actual" >> "$SUMS.part"
  n_done+=1
  bytes_done+=size
  echo "ok $n_done $relpath size=$size sha256=$actual pinned=$([ "$sha" = "-" ] && echo no || echo yes)"
done 3< "$SELECTION"
mv "$SUMS.part" "$SUMS"

if [ "$n_total" -ne 48 ] || [ "$n_done" -ne "$n_total" ] || [ "$bytes_done" -ne 1308423184 ]; then
  echo "FATAL: completed $n_done of $n_total files, $bytes_done bytes (expected 48 / 1308423184)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_done bytes=$bytes_done"
