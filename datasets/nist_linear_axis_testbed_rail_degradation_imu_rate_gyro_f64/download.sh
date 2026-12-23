#!/usr/bin/env bash
# Download the 'Rate Gyroscopes.txt' members of the 14 dated zips of NIST
# "Linear Axis Testbed - Rail Degradation Experiment 01"
# (ark:/88434/mds1081gnt, doi:10.18434/T4/1502585) by HTTP range requests,
# without fetching the whole ~315 MB zips (mostly photos and accelerometer text).
#
#   1. RMM record JSON: identity, license, accessLevel, and the 14 zip sizes and
#      sha256 values must equal the pins in sources.tsv.
#   2. Each zip's published <date>.zip.sha256 file must equal the pin (version pin).
#   3. Each zip's central directory + EOCD (bytes cd_offset..size-1, ~150 KB) is
#      range-fetched and must match its pinned length and sha256; it is parsed
#      (EOCD / zip64 aware) into members.tsv: exactly 300 gyro members
#      (2 directions x 50 runs x 3 speeds) under '<date>/Test 01/Sensor Box Data/X/'.
#   4. Each member is range-fetched (local header + name + slop + compressed data),
#      its local header checked, the deflate data inflated and CRC32/size checked
#      against the central directory; only the raw deflate bytes are kept.
# Resumable at member granularity: validated members are skipped on re-runs.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_linear_axis_testbed_rail_degradation_imu_rate_gyro_f64"
EDIID="6EF435207EF17114E0532457068155831934"
BASE_URL="https://data.nist.gov/od/ds/$EDIID"
RMM_URL="https://data.nist.gov/rmm/records?ediid=$EDIID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
SCRIPTS="$RECIPE_DIR/scripts"
PARALLEL="${PARALLEL:-8}"
SLOP=256        # bytes allowed for a local-header extra field (observed: 0)
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT parallel=$PARALLEL"

CURL=(curl --globoff --fail --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")
export UA

# ----------------------------------------------------------------- record
"${CURL[@]}" --location --max-time 300 --max-filesize 5000000 \
  --output "$DOWNLOAD_DIR/rmm_record.json.part" "$RMM_URL"
python3 -I "$SCRIPTS/check_record.py" "$DOWNLOAD_DIR/rmm_record.json.part" "$RECIPE_DIR"
mv "$DOWNLOAD_DIR/rmm_record.json.part" "$DOWNLOAD_DIR/rmm_record.json"

# ------------------------------------------------------------------- zips
[[ "$(head -n 1 "$SOURCES")" == $'folder_ordinal\tdate\tzip_size\tzip_sha256\tcd_offset\tcd_tail_sha256\tgyro_members\tgyro_compressed_bytes' ]] \
  || { echo "FATAL: sources.tsv header changed" >&2; exit 1; }

fetch_member() {  # $1 first byte, $2 last byte, $3 output .part path; URL in $ZIP_URL
  local want=$(( $2 - $1 + 1 ))
  curl --globoff --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
       --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
       --max-filesize $(( want + 65536 )) --range "$1-$2" --output "$3" "$ZIP_URL" \
    || { echo "curl failed for $3" >&2; rm -f "$3"; return 0; }
  # A 200 (range ignored) or a short body is rejected here; validate re-checks.
  local got; got=$(stat -c %s "$3" 2>/dev/null || echo 0)
  if (( got > want )); then echo "oversized body for $3 ($got > $want)" >&2; rm -f "$3"; fi
  return 0
}
export -f fetch_member

nzip=0; total_members=0; total_bytes=0
while IFS=$'\t' read -r -u 3 ordinal date size sha cd_off cd_sha n_gyro gyro_bytes; do
  [[ "$ordinal" == "folder_ordinal" ]] && continue
  [[ "$date" =~ ^2017[0-9]{4}$ && "$size" =~ ^[0-9]+$ && "$cd_off" =~ ^[0-9]+$ \
     && "$sha" =~ ^[0-9a-f]{64}$ && "$cd_sha" =~ ^[0-9a-f]{64}$ ]] \
    || { echo "FATAL: malformed sources.tsv row for $date" >&2; exit 1; }
  nzip=$((nzip + 1))
  zdir="$DOWNLOAD_DIR/$date"
  mkdir -p "$zdir/gyro"
  url="$BASE_URL/$date.zip"

  # published checksum file = version pin
  "${CURL[@]}" --location --max-time 120 --max-filesize 1024 --output "$zdir/zip.sha256.part" "$url.sha256"
  [[ "$(tr -d ' \r\n' < "$zdir/zip.sha256.part")" == "$sha" ]] \
    || { echo "FATAL: published $date.zip.sha256 != pinned $sha" >&2; exit 1; }
  mv "$zdir/zip.sha256.part" "$zdir/zip.sha256"

  # resolve the 302 once per zip (data.nist.gov -> public S3 cache object)
  loc="$("${CURL[@]}" --max-time 120 --output /dev/null --write-out '%{redirect_url}' "$url" || true)"
  if [[ "$loc" =~ ^https://[A-Za-z0-9.-]+(/[A-Za-z0-9._/-]*)?/$EDIID/$date\.zip$ ]]; then
    ZIP_URL="$loc"
  else
    echo "note: no usable redirect for $date ('$loc'); using $url with --location"
    ZIP_URL="$url"
  fi
  export ZIP_URL
  echo "[$(date -Is)] zip $nzip/14 $date size=$size via $ZIP_URL"

  # central directory + EOCD
  tail_len=$(( size - cd_off ))
  tail="$zdir/cd_tail.bin"
  if ! { [[ -f "$tail" ]] && echo "$cd_sha  $tail" | sha256sum -c --status -; }; then
    "${CURL[@]}" --location --max-time 600 --max-filesize $(( tail_len + 65536 )) \
      --range "$cd_off-$(( size - 1 ))" --output "$tail.part" "$ZIP_URL"
    [[ "$(stat -c %s "$tail.part")" == "$tail_len" ]] \
      || { echo "FATAL: $date tail length $(stat -c %s "$tail.part") != $tail_len" >&2; exit 1; }
    echo "$cd_sha  $tail.part" | sha256sum -c --status - \
      || { echo "FATAL: $date central-directory sha256 mismatch" >&2; exit 1; }
    mv "$tail.part" "$tail"
  fi
  python3 -I "$SCRIPTS/members.py" plan "$RECIPE_DIR" "$date" "$zdir"

  # members, in rounds; each round refetches only what is still missing
  for round in 1 2 3 4 5; do
    python3 -I "$SCRIPTS/members.py" jobs "$zdir" "$SLOP" > "$zdir/jobs.txt"
    njobs=$(wc -l < "$zdir/jobs.txt")
    (( njobs == 0 )) && break
    echo "round $round: fetching $njobs members"
    xargs -P "$PARALLEL" -n 3 bash -c 'fetch_member "$1" "$2" "$3"' _ < "$zdir/jobs.txt"
    python3 -I "$SCRIPTS/members.py" validate "$zdir"
  done
  rm -f "$zdir/jobs.txt"
  python3 -I "$SCRIPTS/members.py" validate "$zdir" --final
  got_bytes=$(find "$zdir/gyro" -name '*.deflate' -printf '%s\n' | awk '{s+=$1} END {print s+0}')
  [[ "$got_bytes" == "$gyro_bytes" ]] || { echo "FATAL: $date member bytes $got_bytes != $gyro_bytes" >&2; exit 1; }
  total_members=$((total_members + n_gyro)); total_bytes=$((total_bytes + got_bytes))
done 3< "$SOURCES"

[[ "$nzip" == 14 && "$total_members" == 4200 ]] || { echo "FATAL: zips=$nzip members=$total_members" >&2; exit 1; }
date -Is > "$DOWNLOAD_DIR/COMPLETE"
echo "[$(date -Is)] download done zips=$nzip members=$total_members member_bytes=$total_bytes"
