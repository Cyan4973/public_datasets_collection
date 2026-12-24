#!/usr/bin/env bash
# Download the pinned Geoscience Australia GNSS Data Archive daily 30-s CRINEX 3
# observation files (<SITE>00CCC_R_20251820000_01D_30S_MO.crx.gz, 2025-07-01,
# the 186 ARGN/AuScope station-days with selection=keep in sources.tsv) and
# validate them.
#
# The archive bucket is not anonymously listable/readable (bare S3 URL -> 403):
# every file is fetched through a presigned URL (1 h expiry) that the anonymous
# API https://data.gnss.ga.gov.au/api/v2/rinexFiles returns per station. The
# URL is therefore requested at run time (again on every resume attempt) and
# never pinned; each file is pinned by name, API fileSize, S3 versionId and,
# where known, sha256.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ga_gnss_archive_rinex3_gps_l1c_carrier_phase_millicycle_i64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
OBS_DIR="$DOWNLOAD_DIR/obs"
API_DIR="$DOWNLOAD_DIR/api"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
API="https://data.gnss.ga.gov.au/api/v2/rinexFiles"
DAY_START="2025-07-01T00%3A00%3A00Z"
DAY_END="2025-07-02T00%3A00%3A00Z"
EXPECTED_FILES=186
EXPECTED_BYTES=1026661678
UA="openzl-public-datasets-ga-gnss/1.0"

mkdir -p "$OBS_DIR" "$API_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

# Ask the API for one station-day; print "size<TAB>versionId<TAB>fileId<TAB>...<TAB>url"
# for the entry named $filename (the API also returns the following day).
resolve() {
  local station="$1" filename="$2" json="$API_DIR/$1.json" code attempt
  for attempt in 1 2 3 4 5 6; do
    code="$(curl --silent --show-error --max-time 120 --user-agent "$UA" --output "$json" \
      --write-out '%{http_code}' \
      "$API?stationId=$station&startDate=$DAY_START&endDate=$DAY_END&filePeriod=01D&rinexVersion=3&fileType=obs" \
      || true)"
    if [ "$code" = "200" ]; then
      python3 -I "$RECIPE_DIR/scripts/discover_probe.py" pick "$json" "$station" "$filename" && return 0
      return 1
    fi
    echo "api $station http=$code attempt=$attempt" >&2
    sleep $((attempt * 10))
  done
  return 1
}

# Liveness: API for the first kept station, then a one-byte range GET of its presigned URL.
first="$(awk -F'\t' 'NR>1 && $15=="keep"{print $1 "\t" $2; exit}' "$SOURCES")"
first_station="${first%%$'\t'*}"
first_name="${first#*$'\t'}"
picked="$(resolve "$first_station" "$first_name")" || { echo "FATAL: API liveness failed for $first_station" >&2; exit 1; }
first_url="${picked##*$'\t'}"
live="$(curl --silent --show-error --location --range 0-0 --max-time 60 --user-agent "$UA" \
  --output /dev/null --write-out '%{http_code}' "$first_url" || true)"
if [ "$live" != "206" ] && [ "$live" != "200" ]; then
  echo "FATAL: liveness check failed for $first_name (HTTP $live)" >&2
  exit 1
fi
echo "liveness=ok api=200 object=$live file=$first_name"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'station\tfilename\tsize_bytes\tversion_id\tfile_id\tsha256\n' > "$plan.part"

count=0
bytes=0
# Tab is IFS whitespace (empty fields would collapse), so split on the unit separator.
while IFS=$'\037' read -r station filename size_bytes version_id file_id created modified pinned_sha \
    receiver rinex l1c_index c1c_index prefix_n prefix_max selection note; do
  [ "$station" != "station" ] || continue
  [ "$selection" = "keep" ] || continue
  case "$filename" in
    "$station"[0-9][0-9][A-Z][A-Z][A-Z]_R_20251820000_01D_30S_MO.crx.gz) ;;
    *) echo "FATAL: unexpected source file name $filename" >&2; exit 1 ;;
  esac
  target="$OBS_DIR/$filename"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$target" "$target.part"
  fi
  if [ -s "$target" ] && [ "$(file_size "$target")" = "$size_bytes" ]; then
    echo "cache_hit $filename bytes=$size_bytes"
  else
    rm -f "$target"
    part="$target.part"
    if [ "$(file_size "$part")" -gt "$size_bytes" ]; then
      rm -f "$part"
    fi
    attempt=0
    while [ "$(file_size "$part")" -lt "$size_bytes" ]; do
      attempt=$((attempt + 1))
      if [ "$attempt" -gt 12 ]; then
        echo "FATAL: could not complete $filename after 12 resumable attempts" >&2
        exit 1
      fi
      # A fresh presigned URL per attempt (they expire after one hour).
      if ! picked="$(resolve "$station" "$filename")"; then
        echo "api resolve failed for $filename attempt=$attempt" >&2
        sleep $((attempt * 30))
        continue
      fi
      IFS=$'\t' read -r api_size api_vid api_fid api_created api_modified api_status url <<< "$picked"
      if [ "$api_size" != "$size_bytes" ] || [ "$api_vid" != "$version_id" ]; then
        echo "FATAL: $filename changed upstream (API size=$api_size versionId=$api_vid; pinned" \
          "size=$size_bytes versionId=$version_id). Rerun discover.sh." >&2
        exit 1
      fi
      echo "fetch $filename bytes=$size_bytes have=$(file_size "$part") attempt=$attempt"
      curl --fail --location --silent --show-error --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url" || sleep $((attempt * 30))
    done
    actual="$(file_size "$part")"
    if [ "$actual" != "$size_bytes" ]; then
      rm -f "$part"
      echo "FATAL: size mismatch $filename expected=$size_bytes actual=$actual" >&2
      exit 1
    fi
    if ! gzip -t "$part" 2>/dev/null; then
      rm -f "$part"
      echo "FATAL: gzip integrity (CRC32/ISIZE) check failed for $filename" >&2
      exit 1
    fi
    head_lines="$(gzip -dc "$part" 2>/dev/null | head -n 3 || true)"
    line1="$(printf '%s\n' "$head_lines" | sed -n 1p)"
    line3="$(printf '%s\n' "$head_lines" | sed -n 3p)"
    case "$line1" in
      "3.0                 COMPACT RINEX FORMAT"*"CRINEX VERS   / TYPE"*) ;;
      *) rm -f "$part"; echo "FATAL: $filename is not CRINEX 3.0: $line1" >&2; exit 1 ;;
    esac
    case "$line3" in
      "     "[34]".0"?"           O"*"RINEX VERSION / TYPE"*) ;;
      *) rm -f "$part"; echo "FATAL: $filename is not a RINEX 3/4 observation file: $line3" >&2; exit 1 ;;
    esac
    mv "$part" "$target"
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  if [ -n "$pinned_sha" ] && [ "$sha" != "$pinned_sha" ]; then
    echo "FATAL: sha256 mismatch $filename expected=$pinned_sha actual=$sha" >&2
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$station" "$filename" "$size_bytes" "$version_id" "$file_id" "$sha" \
    >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < <(tr '\t' '\037' < "$SOURCES")

if [ "$count" != "$EXPECTED_FILES" ] || [ "$bytes" != "$EXPECTED_BYTES" ]; then
  echo "FATAL: expected $EXPECTED_FILES files / $EXPECTED_BYTES bytes, got $count / $bytes" >&2
  exit 1
fi
mv "$plan.part" "$plan"
# Presigned URLs (with temporary credentials) are not kept.
rm -rf "$API_DIR"

# Semantic validation: full CRINEX/RINEX header parse of every file, GPS L1C and
# C1C declared at the indexes and receiver recorded in sources.tsv.
python3 -I "$RECIPE_DIR/scripts/ga_l1c.py" check-downloads \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$SOURCES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
