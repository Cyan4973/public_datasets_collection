#!/usr/bin/env bash
# Download the pinned IDEAM Santa Elena (9100SAN) 2.0-degree CfRadial sweeps
# listed in sources.tsv from the public AWS Open Data bucket s3-radaresideam.
# Only three byte ranges of each 49,358,028-byte object are fetched, by S3
# version id and with If-Match on the pinned ETag:
#   meta.bin  bytes 0 .. meta_len-1   (netCDF header + metadata variables)
#   RHOHV.be  the RHOHV variable block (begin, vsize from sources.tsv)
#   CCORH.be  the CCORH variable block
# Every range response must be HTTP 206 with the exact Content-Range
# (first-last/49358028) and exact length. scripts/sweep_tool.py check-sweep
# then re-parses the file's own header (CDF-1, dims 1351x960, fixed_angle 2.0,
# prt 1/900 s, pulse width 0.8 us, 40 samples, 125 m gates, RHOHV/CCORH short
# with scale 1e-4 / 0.01 and _FillValue -32768 at the pinned offsets) and
# range-checks every code. Only then is the sweep directory renamed into place.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aws_ideam_santa_elena_eec_cfradial_rhohv_ccorh_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SWEEP_DIR="$DOWNLOAD_DIR/sweeps"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/sweep_tool.py"
UA="openzl-public-datasets-ideam-santa-elena-download/1.0"
FILE_SIZE=49358028

mkdir -p "$SWEEP_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_cdf.py"

EXPECTED_FILES="$(awk -F'\t' 'NR>1' "$SOURCES" | wc -l)"
EXPECTED_BYTES="$(awk -F'\t' 'NR>1{s+=$7+$9+$11} END{printf "%d", s}' "$SOURCES")"
echo "pinned sweeps=$EXPECTED_FILES bytes=$EXPECTED_BYTES"

# Liveness: one-byte range GET on the first pinned object (by version id).
first_url="$(awk -F'\t' 'NR==2{print $12}' "$SOURCES")"
code="$(curl --globoff --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" --output /dev/null \
  --write-out '%{http_code}' "$first_url")" || code="000"
[[ "$code" = "206" ]] || { echo "liveness check failed http=$code url=$first_url" >&2; exit 1; }
echo "liveness ok http=$code"

fetch_range() {  # url etag first last dest -> 0 if dest holds exactly bytes first..last
  local url="$1" etag="$2" first="$3" last="$4" dest="$5"
  local want=$((last - first + 1))
  rm -f "$dest.part" "$dest.hdr"
  curl --globoff --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
    --header "If-Match: \"$etag\"" --range "$first-$last" \
    --user-agent "$UA" --dump-header "$dest.hdr" --output "$dest.part" "$url" \
    || { echo "curl failed range=$first-$last url=$url" >&2; return 1; }
  python3 -I "$TOOL" check-range "$dest.hdr" "$first" "$last" "$FILE_SIZE" || return 1
  [[ "$(stat -c %s "$dest.part")" = "$want" ]] || { echo "short range body $(stat -c %s "$dest.part") != $want" >&2; return 1; }
  mv "$dest.part" "$dest"
  rm -f "$dest.hdr"
}

: > "$DOWNLOAD_DIR/check.jsonl.tmp"
count=0
bytes=0
fetched=0
while IFS=$'\t' read -r target sstart key size etag vid meta_len rb rv cb cv url; do
  [[ "$target" != "target" ]] || continue
  row="$target"$'\t'"$sstart"$'\t'"$key"$'\t'"$size"$'\t'"$etag"$'\t'"$vid"$'\t'"$meta_len"$'\t'"$rb"$'\t'"$rv"$'\t'"$cb"$'\t'"$cv"$'\t'"$url"
  [[ "$size" = "$FILE_SIZE" ]] || { echo "sources.tsv size pin $size != $FILE_SIZE for $key" >&2; exit 1; }
  stem="$(basename "$key" .nc)"
  dest="$SWEEP_DIR/$stem"
  if [[ -d "$dest" ]] && python3 -I "$TOOL" check-sweep "$dest" "$row" >> "$DOWNLOAD_DIR/check.jsonl.tmp" 2>/dev/null; then
    :
  else
    rm -rf "$dest"
    tmp="$dest.tmp"
    ok=0
    for attempt in 1 2 3 4 5; do
      rm -rf "$tmp"; mkdir -p "$tmp"
      if fetch_range "$url" "$etag" 0 $((meta_len - 1)) "$tmp/meta.bin" \
         && fetch_range "$url" "$etag" "$rb" $((rb + rv - 1)) "$tmp/RHOHV.be" \
         && fetch_range "$url" "$etag" "$cb" $((cb + cv - 1)) "$tmp/CCORH.be" \
         && python3 -I "$TOOL" check-sweep "$tmp" "$row" >> "$DOWNLOAD_DIR/check.jsonl.tmp"; then
        mv "$tmp" "$dest"
        ok=1
        break
      fi
      echo "invalid or failed sweep key=$key attempt=$attempt; discarding" >&2
      sleep $((attempt * 5))
    done
    (( ok == 1 )) || { rm -rf "$tmp"; echo "giving up on key=$key" >&2; exit 1; }
    fetched=$((fetched + 1))
    sleep 0.2
  fi
  count=$((count + 1))
  bytes=$((bytes + meta_len + rv + cv))
  if (( count % 10 == 0 )); then echo "progress sweeps=$count bytes=$bytes fetched_this_run=$fetched"; fi
done < "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected sweep count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$SWEEP_DIR" -mindepth 1 -maxdepth 1 ! -name '9100SAN-*-PPIVol-*' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra entries in $SWEEP_DIR" >&2; exit 1; }
tmps="$(find "$SWEEP_DIR" -mindepth 1 -maxdepth 1 -name '*.tmp' | wc -l)"
[[ "$tmps" = "0" ]] || { echo "leftover temporary sweep directories in $SWEEP_DIR" >&2; exit 1; }
mv "$DOWNLOAD_DIR/check.jsonl.tmp" "$DOWNLOAD_DIR/check.jsonl"
echo "[$(date -Is)] download done dataset=$DATASET_ID sweeps=$count bytes=$bytes fetched_this_run=$fetched"
