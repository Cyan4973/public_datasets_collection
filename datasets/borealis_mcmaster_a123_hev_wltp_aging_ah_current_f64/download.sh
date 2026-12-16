#!/usr/bin/env bash
# Fetch only the WLTP drive-cycle .mat members of the 95k km and 206k km case
# zips of Borealis dataset doi:10.5683/SP3/23MFNE (v1.1), by HTTP range GET
# against the pinned zip central directories, plus the dataset README and the
# Dataverse dataset record (license evidence). Every member slice is checked
# for exact length, local-header consistency and CRC32 after raw-deflate
# inflation; preflight then decodes every MAT file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="borealis_mcmaster_a123_hev_wltp_aging_ah_current_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$RECIPE_DIR/scripts/borealis_wltp.py"
SELECTION="$RECIPE_DIR/selection.tsv"
ACCESS="https://borealisdata.ca/api/access/datafile"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0"
mkdir -p "$DOWNLOAD_DIR/members/95k" "$DOWNLOAD_DIR/members/206k" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 "$TOOL" selftest

# Small evidence files: bounded single requests.
fetch_small() {
  local target="$1" url="$2" part="$1.part"
  rm -f "$part"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$part" "$url"
  [[ -s "$part" ]] || { echo "empty response for $url" >&2; exit 1; }
  mv "$part" "$target"
}

# One byte range of a zip datafile. Borealis answers with a redirect to a
# freshly presigned object-store URL, so every attempt re-resolves via -L.
# --max-filesize stops a server that ignores Range from streaming the whole zip.
fetch_range() {
  local target="$1" file_id="$2" start="$3" length="$4" part="$1.part" code
  rm -f "$part"
  code="$(curl --globoff --fail --silent --show-error --location \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$((length + 1024))" --range "$start-$((start + length - 1))" \
    --user-agent "$UA" --write-out '%{http_code}' --output "$part" "$ACCESS/$file_id" </dev/null)" || return 1
  if [[ "$code" != "206" ]]; then
    echo "expected HTTP 206 for $file_id bytes $start+$length, got $code"
    rm -f "$part"
    return 1
  fi
  if [[ "$(stat -c %s "$part")" != "$length" ]]; then
    echo "short range for $file_id bytes $start+$length: got $(stat -c %s "$part")"
    rm -f "$part"
    return 1
  fi
  mv "$part" "$target"
}

fetch_small "$DOWNLOAD_DIR/dataverse_dataset.json" \
  "https://borealisdata.ca/api/datasets/:persistentId/?persistentId=doi:10.5683/SP3/23MFNE"
fetch_small "$DOWNLOAD_DIR/readme_652728.txt" "$ACCESS/652728"
[[ "$(md5sum "$DOWNLOAD_DIR/readme_652728.txt" | awk '{print $1}')" == "3895be39f028e7d77c4833db4fa8a5c2" ]] \
  || { echo "README md5 mismatch" >&2; exit 1; }

# Central directory + EOCD of each zip (file_id cd_offset blob_size sha256).
while read -r file_id offset length sha; do
  target="$DOWNLOAD_DIR/cd_$file_id.bin"
  if [[ -f "$target" && "$(sha256sum "$target" | awk '{print $1}')" == "$sha" ]]; then
    echo "reuse cd_$file_id.bin"
    continue
  fi
  ok=0
  for attempt in 1 2 3 4 5; do
    if fetch_range "$target" "$file_id" "$offset" "$length" \
      && [[ "$(sha256sum "$target" | awk '{print $1}')" == "$sha" ]]; then
      ok=1; break
    fi
    echo "central directory attempt $attempt failed for $file_id"; rm -f "$target"; sleep $((attempt * 5))
  done
  [[ "$ok" == 1 ]] || { echo "could not fetch central directory of $file_id" >&2; exit 1; }
  echo "fetched cd_$file_id.bin bytes=$length"
done <<'EOF'
652693 855390955 65166 835b2859d72cb6561b465d77f8487beeae58cf9f088ea8642115ff8f48440a07
652694 1235894628 96967 7981c26d59c8920d2674d07f3c02e014c84a9e56d139947a2f76cac4de2b1439
EOF
python3 "$TOOL" check-cd --selection "$SELECTION" --downloads "$DOWNLOAD_DIR"

# WLTP members: [local header offset, next local header offset) of each.
total=0
count=0
while IFS=$'\t' read -r seq sample_id case cycle test desc start file_id member lho range_bytes csize usize crc; do
  target="$DOWNLOAD_DIR/members/$case/$(printf '%03d' "$seq")_$sample_id.zmember"
  if [[ -f "$target" ]] && python3 "$TOOL" check-member --selection "$SELECTION" --seq "$seq" --path "$target" </dev/null 2>/dev/null; then
    echo "reuse $(basename "$target")"
  else
    rm -f "$target"
    ok=0
    for attempt in 1 2 3 4 5 6; do
      if fetch_range "$target" "$file_id" "$lho" "$range_bytes" \
        && python3 "$TOOL" check-member --selection "$SELECTION" --seq "$seq" --path "$target" </dev/null; then
        ok=1; break
      fi
      echo "member attempt $attempt failed for $sample_id"; rm -f "$target"; sleep $((attempt * 5))
    done
    [[ "$ok" == 1 ]] || { echo "could not fetch a valid copy of $member" >&2; exit 1; }
    echo "fetched $(basename "$target") bytes=$range_bytes crc32=$crc"
  fi
  total=$((total + range_bytes))
  count=$((count + 1))
done < <(tail -n +2 "$SELECTION")
[[ "$count" == "351" ]] || { echo "selection row count changed: $count" >&2; exit 1; }
[[ "$total" == "1016216799" ]] || { echo "member byte total changed: $total" >&2; exit 1; }

python3 "$TOOL" preflight --selection "$SELECTION" --downloads "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$count bytes=$total"
