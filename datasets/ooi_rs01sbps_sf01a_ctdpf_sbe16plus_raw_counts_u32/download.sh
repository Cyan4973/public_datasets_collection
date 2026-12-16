#!/usr/bin/env bash
# Fetch the pinned CTDPFA102 (Sea-Bird SBE 16plus V2 on the OOI RS01SBPS-SF01A
# shallow profiler) raw port-agent day files listed in sources.tsv (selected by
# discover.sh) and apply the full semantic day screen to each one: port-agent
# XOR checksum, strict 26-hex SBE 16plus V2 format-0 records, no other hex
# layout in the day, complete UTC day, plausible raw ranges, live series and
# a profiling (not parked) pressure record.
# A file that downloads correctly but fails the day screen is recorded as
# screen-rejected in download_plan.tsv and deleted; transport failures, size
# or ETag mismatches and decoder crashes are fatal.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ooi_rs01sbps_sf01a_ctdpf_sbe16plus_raw_counts_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ooi-ctdpf-download/1.0"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES="$(( $(grep -c . "$SOURCES") - 1 ))"
EXPECTED_BYTES="$(awk -F'\t' 'NR > 1 {s += $4} END {printf "%d", s}' "$SOURCES")"
MIN_ACCEPTED_PERCENT=85
# Bump when the day screen changes: cached rejections from another screen
# version are ignored and the day is re-fetched and re-screened.
SCREEN_VERSION=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID files=$EXPECTED_FILES pinned_bytes=$EXPECTED_BYTES"

python3 -I "$RECIPE_DIR/scripts/ctd.py" selftest

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
PLAN_TMP="$PLAN.part"
REJECTED="$DOWNLOAD_DIR/screen_rejected.tsv"   # day, etag, reason, screen_version: survives re-runs
touch "$REJECTED"
printf 'day\tfilename\tsize_bytes\tetag\tlast_modified\tsha256\tstatus\turl\n' > "$PLAN_TMP"

count=0
accepted=0
fetched_bytes=0
while IFS=$'\t' read -r slot day filename size_bytes etag last_modified url; do
  [[ "$slot" != "slot" ]] || continue
  count=$((count + 1))
  prior="$(awk -F'\t' -v d="$day" -v e="$etag" -v v="$SCREEN_VERSION" '$1 == d && $2 == e && $4 == v {print $3}' "$REJECTED" | tail -1)"
  if [[ -n "$prior" ]]; then
    echo "screen_rejected (cached) day=$day reason=$prior"
    printf '%s\t%s\t%s\t%s\t%s\t\t%s\t%s\n' "$day" "$filename" "$size_bytes" "$etag" "$last_modified" "rejected: $prior" "$url" >> "$PLAN_TMP"
    continue
  fi
  target="$DOWNLOAD_DIR/$filename"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]]; then
    echo "cache_hit day=$day bytes=$size_bytes"
  else
    rm -f "$target"
    # Confirm the upstream object is still the pinned one (nginx ETag = hex mtime-size).
    remote_etag="$(curl --silent --show-error --fail --location --head --max-time 60 \
      --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" "$url" \
      | tr -d '\r' | awk -F': ' 'tolower($1)=="etag"{gsub(/"/,"",$2); print $2}' | tail -1)"
    if [[ "$remote_etag" != "$etag" ]]; then
      echo "ETag mismatch day=$day expected=$etag remote=$remote_etag" >&2
      exit 1
    fi
    part="$target.part"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size_bytes" ]]; then
      rm -f "$part"
    fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" != "$size_bytes" ]]; then
      echo "fetch day=$day bytes=$size_bytes"
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url"
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "size mismatch day=$day expected=$size_bytes actual=$actual" >&2
      exit 1
    fi
    mv "$part" "$target"
    fetched_bytes=$((fetched_bytes + size_bytes))
  fi
  set +e
  msg="$(python3 -I "$RECIPE_DIR/scripts/ctd.py" check-file --file "$target" --day "$day" --size "$size_bytes" 2>&1)"
  rc=$?
  set -e
  echo "$msg"
  if [[ "$rc" == 0 ]]; then
    sha="$(sha256sum "$target" | awk '{print $1}')"
    printf '%s\t%s\t%s\t%s\t%s\t%s\taccepted\t%s\n' "$day" "$filename" "$size_bytes" "$etag" "$last_modified" "$sha" "$url" >> "$PLAN_TMP"
    accepted=$((accepted + 1))
  elif [[ "$rc" == 3 ]]; then
    reason="$(sed -n 's/^ERROR: //p' <<<"$msg" | tail -1 | tr '\t' ' ')"
    echo "screen_rejected day=$day reason=$reason; removing $target"
    printf '%s\t%s\t%s\t%s\n' "$day" "$etag" "$reason" "$SCREEN_VERSION" >> "$REJECTED"
    printf '%s\t%s\t%s\t%s\t%s\t\t%s\t%s\n' "$day" "$filename" "$size_bytes" "$etag" "$last_modified" "rejected: $reason" "$url" >> "$PLAN_TMP"
    rm -f "$target"
  else
    echo "decoder failure day=$day rc=$rc" >&2
    exit 1
  fi
done < "$SOURCES"

[[ "$count" == "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
if (( accepted * 100 < EXPECTED_FILES * MIN_ACCEPTED_PERCENT )); then
  echo "only $accepted of $EXPECTED_FILES days passed the day screen (< ${MIN_ACCEPTED_PERCENT}%)" >&2
  exit 1
fi
mv "$PLAN_TMP" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count accepted=$accepted fetched_this_run=$fetched_bytes"
