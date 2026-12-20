#!/usr/bin/env bash
# Fetch the pinned time-tag files of Harvard Dataverse doi:10.7910/DVN/3ODODO
# (version 2.0, CC0-1.0): the version-pinned dataset record (license and file
# metadata), the dataset README, the 7 Bob .dat files whole, and a bounded
# prefix of exactly 8,000,000 records (bytes 0-71999999) of each of the 7 Alice
# .dat files by HTTP range GET. sources.tsv pins every datafile id, name, size
# and MD5 (whole files) or head/prefix-tail window SHA-256 (prefixes).
#
# /api/access/datafile/<id> answers 303 to a freshly signed S3 URL, so every
# request re-resolves it. Transfers are resumable (.part, curl -C - or appended
# ranges) and bounded by stall limits (--speed-limit/--speed-time), never by
# --max-time. Every payload is validated (size, MD5 or window hashes, 9-byte
# framing, channel set, first tag 0, bounded backward steps) before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_passive_tbqkd_uqd_photon_timetags_u64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$RECIPE_DIR/scripts/tbqkd.py"
SOURCES="$RECIPE_DIR/sources.tsv"
ACCESS="https://dataverse.harvard.edu/api/access/datafile"
DATASET_API="https://dataverse.harvard.edu/api/datasets/:persistentId/versions/2.0?persistentId=doi:10.7910/DVN/3ODODO"
README_ID=6933509
README_MD5=200bab2834c833e5c986c09c9f875221
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0"
EXPECTED_FILES=14
EXPECTED_BYTES=639870048
mkdir -p "$DOWNLOAD_DIR/bob" "$DOWNLOAD_DIR/alice" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

py() { python3 -I "$TOOL" "$@"; }
py selftest

fetch_small() {
  local target="$1" url="$2" part="$1.part"
  rm -f "$part"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$part" "$url" </dev/null
  [[ -s "$part" ]] || { echo "empty response for $url" >&2; exit 1; }
  mv "$part" "$target"
}

fetch_small "$DOWNLOAD_DIR/dataset_v2.0.json" "$DATASET_API"
py check-meta --sources "$SOURCES" --dataset-json "$DOWNLOAD_DIR/dataset_v2.0.json"
fetch_small "$DOWNLOAD_DIR/README_$README_ID.txt" "$ACCESS/$README_ID"
[[ "$(md5sum "$DOWNLOAD_DIR/README_$README_ID.txt" | awk '{print $1}')" == "$README_MD5" ]] \
  || { echo "README md5 mismatch" >&2; exit 1; }
grep -q "156.25ps" "$DOWNLOAD_DIR/README_$README_ID.txt" || { echo "README no longer states the 156.25 ps tick" >&2; exit 1; }

# Whole file, resumable with curl -C - (each attempt re-resolves the redirect).
fetch_whole() {
  local target="$1" file_id="$2" size="$3" part="$1.part" have attempt
  for attempt in $(seq 1 20); do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > size )); then rm -f "$part"; have=0; fi
    (( have == size )) && break
    curl --globoff --fail --silent --show-error --location -C - \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((size + 1048576))" --user-agent "$UA" \
      --output "$part" "$ACCESS/$file_id" </dev/null \
      || { echo "  $file_id: attempt $attempt failed at $(stat -c %s "$part" 2>/dev/null || echo 0)/$size; retrying"; sleep $(( attempt < 6 ? attempt * 5 : 30 )); }
  done
  [[ -f "$part" && "$(stat -c %s "$part")" == "$size" ]] || { echo "could not complete $file_id" >&2; return 1; }
  mv "$part" "$target"
}

# Byte range [0, length) of one datafile, resumable by appending the missing
# tail after checking HTTP 206 and the exact Content-Range start.
fetch_prefix() {
  local target="$1" file_id="$2" length="$3"
  local part="$1.part" chunk="$1.chunk" hdr="$1.hdr" have s e code cr attempt
  for attempt in $(seq 1 30); do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > length )); then rm -f "$part"; have=0; fi
    (( have == length )) && break
    s=$have; e=$((length - 1))
    rm -f "$chunk" "$hdr"
    code="$(curl --globoff --fail --silent --show-error --location \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((length - have + 1048576))" --range "$s-$e" \
      --dump-header "$hdr" --user-agent "$UA" --write-out '%{http_code}' \
      --output "$chunk" "$ACCESS/$file_id" </dev/null)" || true
    cr="$(grep -i '^content-range:' "$hdr" 2>/dev/null | tail -n 1 | tr -d '\r' | awk '{print $3}')" || cr=""
    if [[ "$code" == "206" && "$cr" == "$s-"* && -f "$chunk" ]]; then
      cat "$chunk" >> "$part"
      echo "  $file_id: +$(stat -c %s "$chunk") bytes ($(stat -c %s "$part")/$length)"
    else
      echo "  $file_id: attempt $attempt got http=$code content-range=$cr; retrying"
      sleep $(( attempt < 6 ? attempt * 5 : 30 ))
    fi
    rm -f "$chunk" "$hdr"
  done
  [[ -f "$part" && "$(stat -c %s "$part")" == "$length" ]] || { echo "could not complete range $file_id 0-$((length - 1))" >&2; return 1; }
  mv "$part" "$target"
}

declare -A LOCAL
while IFS=$'\t' read -r sid rel; do LOCAL[$sid]="$rel"; done < <(py local-name --sources "$SOURCES")

total=0
count=0
while IFS=$'\t' read -r station scenario sid file_id directory filename file_bytes md5 fetch_bytes head_sha ptail_sha; do
  target="$DOWNLOAD_DIR/${LOCAL[$sid]}"
  if [[ -f "$target" ]] && py check-file --sources "$SOURCES" --sample-id "$sid" --path "$target" </dev/null; then
    echo "reuse $sid"
  else
    rm -f "$target"
    ok=0
    for round in 1 2 3; do
      echo "[$(date -Is)] fetching $sid ($filename, datafile $file_id, $fetch_bytes of $file_bytes bytes, round $round)"
      if (( fetch_bytes < file_bytes )); then
        fetch_prefix "$target" "$file_id" "$fetch_bytes" || true
      else
        fetch_whole "$target" "$file_id" "$fetch_bytes" || true
      fi
      if [[ -f "$target" ]] && py check-file --sources "$SOURCES" --sample-id "$sid" --path "$target" </dev/null; then
        ok=1; break
      fi
      echo "$sid failed validation; discarding and refetching"
      rm -f "$target" "$target.part"
    done
    [[ "$ok" == 1 ]] || { echo "could not fetch a valid copy of $sid" >&2; exit 1; }
  fi
  total=$((total + fetch_bytes))
  count=$((count + 1))
done < <(tail -n +2 "$SOURCES")
[[ "$count" == "$EXPECTED_FILES" ]] || { echo "source row count changed: $count" >&2; exit 1; }
[[ "$total" == "$EXPECTED_BYTES" ]] || { echo "pinned byte total changed: $total" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
