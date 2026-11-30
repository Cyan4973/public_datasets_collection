#!/usr/bin/env bash
# Range-fetch the pinned LAS 1.3 .wdp/.las raw-deflate members (sources.tsv)
# out of the NYU UltraViolet per-tile zips. Network I/O is curl only; Python
# only validates what curl fetched (inflate, size, CRC32, LAS/WDP magic).
set -euo pipefail

DATASET_ID="nyu_dublin2015_riegl_fwf_lidar_waveform_u8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
mkdir -p "$DATA_DIR"
DATA_DIR="$(cd "$DATA_DIR" && pwd)"
DL_DIR="$DATA_DIR/downloads/$DATASET_ID"
MEMBER_DIR="$DL_DIR/members"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$MEMBER_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

API="https://ultraviolet.library.nyu.edu/api/records/aqjnq-6c976"
SOURCES="$RECIPE_DIR/sources.tsv"
FWF="$RECIPE_DIR/scripts/fwf.py"
CURL_COMMON=(curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120)

echo "[$(date -Is)] download start dataset=$DATASET_ID data_dir=$DATA_DIR"

# 1. Record metadata and file listing: license and pinned zip size/checksum drift check.
"${CURL_COMMON[@]}" --max-time 300 -o "$DL_DIR/record.json.part" "$API"
"${CURL_COMMON[@]}" --max-time 300 -o "$DL_DIR/files.json.part" "$API/files"
mv "$DL_DIR/record.json.part" "$DL_DIR/record.json"
mv "$DL_DIR/files.json.part" "$DL_DIR/files.json"
python3 -I "$FWF" check-meta --sources "$SOURCES" --record "$DL_DIR/record.json" --files "$DL_DIR/files.json"

# 2. Members: byte ranges of the raw deflate streams, resumed by appending the missing tail.
n_done=0
n_total=0
while IFS=$'\t' read -r sample_id flight tile zip_key zip_size zip_checksum kind member data_offset csize usize crc; do
  [[ "$sample_id" == "sample_id" ]] && continue
  n_total=$((n_total + 1))
  name="${member##*/}.deflate"
  final="$MEMBER_DIR/$name"
  part="$final.part"
  if [[ -f "$final" ]]; then
    if [[ "$(stat -c %s "$final")" == "$csize" ]]; then
      n_done=$((n_done + 1))
      continue
    fi
    echo "size mismatch for existing $name; refetching"
    rm -f "$final"
  fi
  url="$API/files/$zip_key/content"
  for attempt in 1 2 3 4 5; do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > csize )); then
      rm -f "$part"
      have=0
    fi
    (( have == csize )) && break
    start=$((data_offset + have))
    end=$((data_offset + csize - 1))
    echo "[$(date -Is)] fetch $kind $member bytes $start-$end (have $have of $csize, attempt $attempt)"
    chunk="$part.chunk"
    rm -f "$chunk"
    if "${CURL_COMMON[@]}" --max-filesize $((csize - have + 1024)) -r "$start-$end" -o "$chunk" "$url"; then
      :
    else
      echo "curl failed for $member (attempt $attempt)"
    fi
    if [[ -f "$chunk" ]]; then
      got="$(stat -c %s "$chunk")"
      if (( got > csize - have )); then
        echo "server returned $got bytes for a $((csize - have))-byte range; discarding"
        rm -f "$chunk"
      else
        cat "$chunk" >> "$part"
        rm -f "$chunk"
      fi
    fi
  done
  if [[ ! -f "$part" || "$(stat -c %s "$part")" != "$csize" ]]; then
    echo "ERROR: incomplete member $member" >&2
    exit 1
  fi
  if ! python3 -I "$FWF" check-member --sources "$SOURCES" --member "$member" --path "$part"; then
    echo "ERROR: invalid member payload $member; removing partial file" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$final"
  n_done=$((n_done + 1))
done < "$SOURCES"

echo "[$(date -Is)] download done dataset=$DATASET_ID members=$n_done/$n_total bytes=$(du -sb "$DL_DIR" | cut -f1)"
