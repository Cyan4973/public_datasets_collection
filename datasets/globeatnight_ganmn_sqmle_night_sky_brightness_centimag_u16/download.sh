#!/usr/bin/env bash
# Fetch 10 pinned official GaN-MN monthly CSVs (Globe at Night Sky Brightness
# Monitoring Network, NOIRLab; CC BY 4.0) from their Google Drive file IDs
# (resolved from the bit.ly links on https://globeatnight.org/gan-mn/).
# Each file must have the pinned byte count, the exact BOM-prefixed header, a
# CRLF-terminated last row and first/last received_utc inside its month.
# The SHA-256 of every file is recorded in download_manifest.tsv (and checked
# against months.tsv when a value is pinned there).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="globeatnight_ganmn_sqmle_night_sky_brightness_centimag_u16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TABLE="$RECIPE_DIR/months.tsv"
HELPER="$RECIPE_DIR/scripts/ganmn.py"
UA="openzl-public-datasets-ganmn/1.0"
EXPECTED_TOTAL_BYTES=2120765074
EXPECTED_FILES=10

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$HELPER" selftest

fsize() { wc -c < "$1" | tr -d ' '; }
looks_html() {
  # Drive quota / virus-scan / login interstitials are HTML, never CSV.
  local f="$1"
  [ -s "$f" ] || return 1
  head -c 512 "$f" | tr 'A-Z' 'a-z' | grep -q -E '<!doctype|<html|<head|<title'
}
check_headers() {
  # $1 header dump, $2 expected file name, $3 expected total bytes
  local h="$1" name="$2" size="$3" total disp
  [ -s "$h" ] || return 0
  if grep -i -q '^content-type:[[:space:]]*text/html' "$h"; then
    echo "FATAL: $name: Drive returned text/html (quota exceeded or interstitial page); partial kept, rerun later to resume" >&2
    return 3
  fi
  total="$(grep -i '^content-range:' "$h" | tail -n 1 | tr -d '\r' | sed -n 's#.*/\([0-9][0-9]*\)$#\1#p')"
  if [ -n "$total" ] && [ "$total" != "$size" ]; then
    echo "FATAL: $name: Content-Range total $total != pinned $size (file replaced upstream?)" >&2
    return 1
  fi
  if [ -z "$total" ] && grep -i -q '^HTTP/[0-9.]* 200' "$h" && grep -i -q '^content-disposition:' "$h"; then
    # full (non-resumed) response: Content-Length is the whole file
    total="$(grep -i '^content-length:' "$h" | tail -n 1 | tr -d '\r' | sed -n 's#^[^:]*:[[:space:]]*\([0-9][0-9]*\)$#\1#p')"
    if [ -n "$total" ] && [ "$total" != "$size" ]; then
      echo "FATAL: $name: Content-Length $total != pinned $size (file replaced upstream?)" >&2
      return 1
    fi
  fi
  disp="$(grep -i '^content-disposition:' "$h" | tail -n 1 | tr -d '\r')"
  if [ -n "$disp" ] && ! printf '%s' "$disp" | grep -q -F "filename=\"$name\""; then
    echo "FATAL: $name: unexpected Content-Disposition: $disp" >&2
    return 1
  fi
  return 0
}

sums="$DL/download_manifest.tsv"
printf 'file_name\tsha256\tbytes\tdrive_id\n' > "$sums.tmp"
total=0
count=0
while IFS=$'\t' read -r -u 3 tag file_name drive_id size_bytes sha256 last_modified; do
  [ "$tag" = "tag" ] && continue
  url="https://drive.usercontent.google.com/download?id=${drive_id}&export=download&confirm=t"
  out="$DL/$file_name"
  part="$out.part"
  hdr="$out.headers"

  if [ -f "$out" ] && [ "$(fsize "$out")" = "$size_bytes" ]; then
    echo "cache_hit $file_name"
  else
    rm -f "$out"
    for attempt in 1 2 3 4 5 6 7 8; do
      have=0
      [ -f "$part" ] && have="$(fsize "$part")"
      if [ "$have" -gt "$size_bytes" ]; then
        echo "WARN: $file_name partial larger than pinned size; restarting"
        rm -f "$part"; have=0
      fi
      [ "$have" = "$size_bytes" ] && break
      echo "fetch $file_name attempt=$attempt resume_from=$have"
      rc=0
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        --user-agent "$UA" -D "$hdr" -o "$part" "$url" || rc=$?
      if looks_html "$part"; then
        rm -f "$part"
        echo "FATAL: $file_name: received an HTML page instead of CSV (Google Drive quota exceeded or interstitial); rerun later" >&2
        exit 1
      fi
      hrc=0
      check_headers "$hdr" "$file_name" "$size_bytes" || hrc=$?
      if [ "$hrc" = 3 ]; then exit 1; fi           # quota page: keep resumable partial
      if [ "$hrc" != 0 ]; then rm -f "$part"; exit 1; fi  # upstream file changed
      if [ "$rc" != 0 ]; then
        echo "curl exit $rc for $file_name; sleeping before retry"
        sleep $((15 * attempt))
      fi
    done
    [ -f "$part" ] && [ "$(fsize "$part")" = "$size_bytes" ] || {
      echo "FATAL: $file_name incomplete after retries ($( [ -f "$part" ] && fsize "$part" || echo 0 ) of $size_bytes bytes); rerun to resume" >&2
      exit 1
    }
    mv "$part" "$out"
  fi
  rm -f "$hdr"

  # semantic payload check (size, BOM + exact header, CRLF tail, month range)
  python3 -I "$HELPER" check-csv --file "$out" --size "$size_bytes" --tag "$tag"
  got="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$sha256" != "-" ] && [ "$got" != "$sha256" ]; then
    echo "FATAL: $file_name sha256 $got != pinned $sha256 (file replaced upstream?)" >&2
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\n' "$file_name" "$got" "$size_bytes" "$drive_id" >> "$sums.tmp"
  echo "ok $file_name bytes=$size_bytes sha256=$got"
  total=$((total + size_bytes))
  count=$((count + 1))
done 3< "$TABLE"
mv "$sums.tmp" "$sums"

[ "$count" = "$EXPECTED_FILES" ] || { echo "FATAL: expected $EXPECTED_FILES files, got $count" >&2; exit 1; }
[ "$total" = "$EXPECTED_TOTAL_BYTES" ] || { echo "FATAL: total bytes $total != $EXPECTED_TOTAL_BYTES" >&2; exit 1; }
echo "download_ok files=$count bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
