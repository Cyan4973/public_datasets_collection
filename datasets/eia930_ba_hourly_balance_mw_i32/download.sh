#!/usr/bin/env bash
# Download the 22 complete EIA-930 six-month BALANCE CSVs (2015 H2 .. 2026 H1).
#
# eia.gov ignores HTTP Range requests, so each file is fetched whole into a
# fresh .part file (no curl -C -). EIA reissues these files with new sizes and
# checksums, so nothing is pinned by hash: every file is validated semantically
# (scripts/validate_download.py) and the observed size, md5 and Last-Modified
# are recorded in the log and in $DATA_DIR/logs/<id>/observed_sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eia930_ba_hourly_balance_mw_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
VALIDATOR="$RECIPE_DIR/scripts/validate_download.py"
UA="openzl-public-datasets-eia930/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

OBSERVED="$LOG_DIR/observed_sources.tsv"
printf 'period_id\tfile\tbytes\tmd5\tlast_modified\tvalidation\n' > "$OBSERVED.tmp"

record() {
  local period="$1" file="$2" line="$3" lastmod="$4"
  local bytes md5
  bytes="$(sed -n 's/.* bytes=\([0-9]*\).*/\1/p' <<<"$line")"
  md5="$(sed -n 's/.* md5=\([0-9a-f]*\).*/\1/p' <<<"$line")"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$period" "$file" "$bytes" "$md5" "$lastmod" "$line" >> "$OBSERVED.tmp"
}

n=0
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r period year first_month last_month url; do
  [ -n "$period" ] || continue
  n=$((n + 1))
  name="$(basename "$url")"
  out="$DOWNLOAD_DIR/$name"
  hdr="$DOWNLOAD_DIR/$name.headers"

  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if line="$(python3 -I "$VALIDATOR" "$out" "$period" "$year" "$first_month" "$last_month")"; then
      lastmod="$(tr -d '\r' < "$hdr" 2>/dev/null | sed -n 's/^[Ll]ast-[Mm]odified: *//p' | tail -1)"
      echo "cache_hit $line"
      record "$period" "$name" "$line" "${lastmod:-unknown}"
      continue
    fi
    echo "cached $name failed validation; re-downloading"
    rm -f "$out"
  fi

  # Liveness: HEAD (Range is ignored by eia.gov). A missing file is served as
  # a 200 text/html soft-404, so the content type must not be HTML.
  head_out="$(curl -sS -I -L --max-time 60 --retry 5 --retry-delay 5 --retry-all-errors \
    --user-agent "$UA" "$url" | tr -d '\r')"
  status="$(grep -E '^HTTP/' <<<"$head_out" | grep -v 'Connection established' | tail -1 | awk '{print $2}')"
  ctype="$(grep -i '^content-type:' <<<"$head_out" | tail -1 | cut -d' ' -f2-)"
  if [ "$status" != "200" ] || grep -qi 'text/html' <<<"$ctype"; then
    echo "FATAL: $name not live (status=$status content-type=$ctype)" >&2
    exit 1
  fi

  echo "[$(date -Is)] fetching $period $url"
  rm -f "$out.part" "$hdr.part"
  curl -fL --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --max-filesize 250000000 --user-agent "$UA" \
    --dump-header "$hdr.part" --output "$out.part" "$url"
  line="$(python3 -I "$VALIDATOR" "$out.part" "$period" "$year" "$first_month" "$last_month")"
  mv "$hdr.part" "$hdr"
  mv "$out.part" "$out"
  lastmod="$(tr -d '\r' < "$hdr" | sed -n 's/^[Ll]ast-[Mm]odified: *//p' | tail -1)"
  echo "downloaded $line last_modified=${lastmod:-unknown}"
  record "$period" "$name" "$line" "${lastmod:-unknown}"
done

mv "$OBSERVED.tmp" "$OBSERVED"
count="$(tail -n +2 "$OBSERVED" | wc -l | tr -d ' ')"
expected="$(tail -n +2 "$SOURCES" | grep -c .)"
if [ "$count" != "$expected" ]; then
  echo "FATAL: validated $count of $expected files" >&2
  exit 1
fi
total="$(tail -n +2 "$OBSERVED" | awk -F'\t' '{s+=$3} END {print s}')"
echo "files=$count total_bytes=$total observed=$OBSERVED"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
