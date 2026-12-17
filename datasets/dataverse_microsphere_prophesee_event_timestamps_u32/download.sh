#!/usr/bin/env bash
# Fetch only the N.csv event members of the 16 recording zips in 4um/10x_low of
# Harvard Dataverse doi:10.7910/DVN/4DTC8B (version 2.0), by HTTP range GET
# against the pinned zip central directories (the AVI members are never
# fetched), plus the version-pinned dataset record (license evidence), the
# dataset README and the 10x_low parameter_settings.json.
#
# Every range request re-resolves /api/access/datafile/<id> (303 -> freshly
# signed S3 URL; signatures expire after one hour). Member slices are resumable
# (.part + appended ranges, stall-based --speed-limit/--speed-time, no
# --max-time) and validated by check-member: local header vs central directory,
# raw-deflate length and CRC32, and full CSV semantics (headerless x,y,p,t,
# x<1280, y<720, p in {0,1}, t non-decreasing and < 2^32).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_microsphere_prophesee_event_timestamps_u32"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$RECIPE_DIR/scripts/microsphere_events.py"
SELECTION="$RECIPE_DIR/selection.tsv"
ACCESS="https://dataverse.harvard.edu/api/access/datafile"
DATASET_API="https://dataverse.harvard.edu/api/datasets/:persistentId/versions/2.0?persistentId=doi:10.7910/DVN/4DTC8B"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0"
EXPECTED_MEMBERS=16
EXPECTED_MEMBER_BYTES=949851521
mkdir -p "$DOWNLOAD_DIR/members" "$DOWNLOAD_DIR/cd" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

py() { python3 -I "$TOOL" "$@"; }
py selftest

# Small evidence files: bounded single requests.
fetch_small() {
  local target="$1" url="$2" part="$1.part"
  rm -f "$part"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$part" "$url" </dev/null
  [[ -s "$part" ]] || { echo "empty response for $url" >&2; exit 1; }
  mv "$part" "$target"
}
check_md5() {
  [[ "$(md5sum "$1" | awk '{print $1}')" == "$2" ]] || { echo "md5 mismatch for $1" >&2; exit 1; }
}

fetch_small "$DOWNLOAD_DIR/dataset_v2.0.json" "$DATASET_API"
py check-meta --selection "$SELECTION" --dataset-json "$DOWNLOAD_DIR/dataset_v2.0.json"
fetch_small "$DOWNLOAD_DIR/README_14329127.md" "$ACCESS/14329127"
check_md5 "$DOWNLOAD_DIR/README_14329127.md" e8744b6969794454e98e7dba0bfd6309
fetch_small "$DOWNLOAD_DIR/parameter_settings_10x_low_14135831.json" "$ACCESS/14135831"
check_md5 "$DOWNLOAD_DIR/parameter_settings_10x_low_14135831.json" ccab20fbedbac324e1cf845cff376370

# Resumable byte range [start, start+length) of one datafile into target.
# Each attempt re-requests the Dataverse access URL (fresh signed redirect)
# for the missing tail only and appends what arrived, after checking that the
# server answered 206 with the exact Content-Range start.
fetch_range() {
  local target="$1" file_id="$2" start="$3" length="$4"
  local part="$1.part" chunk="$1.chunk" hdr="$1.hdr" have s e code cr attempt
  for attempt in $(seq 1 30); do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > length )); then rm -f "$part"; have=0; fi
    (( have == length )) && break
    s=$((start + have)); e=$((start + length - 1))
    rm -f "$chunk" "$hdr"
    code="$(curl --globoff --fail --silent --show-error --location \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((length - have + 1048576))" --range "$s-$e" \
      --dump-header "$hdr" --user-agent "$UA" --write-out '%{http_code}' \
      --output "$chunk" "$ACCESS/$file_id" </dev/null)" || true
    cr="$(grep -i '^content-range:' "$hdr" 2>/dev/null | tail -n 1 | tr -d '\r' | awk '{print $3}')" || cr=""
    if [[ "$code" == "206" && "$cr" == "$s-$e/"* && -f "$chunk" ]]; then
      cat "$chunk" >> "$part"
      echo "  $file_id: +$(stat -c %s "$chunk") bytes ($((have + $(stat -c %s "$chunk")))/$length)"
    else
      echo "  $file_id: attempt $attempt got http=$code content-range=$cr; retrying"
      sleep $(( attempt < 6 ? attempt * 5 : 30 ))
    fi
    rm -f "$chunk" "$hdr"
  done
  [[ -f "$part" && "$(stat -c %s "$part")" == "$length" ]] || { echo "could not complete range $file_id $start+$length"; return 1; }
  mv "$part" "$target"
}

# Central directory + EOCD of each zip: bytes [cd_offset, zip_size).
while IFS=$'\t' read -r seq sample_id condition recording file_id zip_size zip_md5 cd_offset cd_bytes cd_sha256 rest; do
  target="$DOWNLOAD_DIR/cd/$file_id.bin"
  if [[ -f "$target" && "$(sha256sum "$target" | awk '{print $1}')" == "$cd_sha256" ]]; then
    continue
  fi
  rm -f "$target" "$target.part"
  fetch_range "$target" "$file_id" "$cd_offset" "$cd_bytes"
  [[ "$(sha256sum "$target" | awk '{print $1}')" == "$cd_sha256" ]] \
    || { echo "central directory sha256 mismatch for $file_id" >&2; rm -f "$target"; exit 1; }
  echo "fetched cd $file_id ($cd_bytes bytes)"
done < <(tail -n +2 "$SELECTION")
py check-cd --selection "$SELECTION" --downloads "$DOWNLOAD_DIR"

# CSV members: [local header offset, next local header offset).
total=0
count=0
while IFS=$'\t' read -r seq sample_id condition recording file_id zip_size zip_md5 cd_offset cd_bytes cd_sha256 member csv_lho range_bytes comp_size uncomp_size crc32 flags; do
  target="$DOWNLOAD_DIR/members/$(printf '%02d' "$seq")_$sample_id.zmember"
  if [[ -f "$target" ]] && py check-member --selection "$SELECTION" --seq "$seq" --path "$target" </dev/null; then
    echo "reuse $(basename "$target")"
  else
    rm -f "$target"
    ok=0
    for round in 1 2 3; do
      echo "[$(date -Is)] fetching $sample_id $member (datafile $file_id, $range_bytes bytes, round $round)"
      if fetch_range "$target" "$file_id" "$csv_lho" "$range_bytes" \
        && py check-member --selection "$SELECTION" --seq "$seq" --path "$target" </dev/null; then
        ok=1; break
      fi
      echo "member $sample_id failed validation; discarding and refetching"
      rm -f "$target" "$target.part"
    done
    [[ "$ok" == 1 ]] || { echo "could not fetch a valid copy of $sample_id" >&2; exit 1; }
  fi
  total=$((total + range_bytes))
  count=$((count + 1))
done < <(tail -n +2 "$SELECTION")
[[ "$count" == "$EXPECTED_MEMBERS" ]] || { echo "selection row count changed: $count" >&2; exit 1; }
[[ "$total" == "$EXPECTED_MEMBER_BYTES" ]] || { echo "member byte total changed: $total" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$count bytes=$total"
