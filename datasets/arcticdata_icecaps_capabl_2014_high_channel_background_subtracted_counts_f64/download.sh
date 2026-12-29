#!/usr/bin/env bash
# Fetch, for all 63 CAPABL 2014 c1 daily files of the Arctic Data Center
# package doi:10.18739/A2QB9V62J (CC BY 4.0), only the 16 KB NetCDF-3 (CDF-2)
# header prefix and the contiguous big-endian HBSR byte span, via HTTP ranges.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="arcticdata_icecaps_capabl_2014_high_channel_background_subtracted_counts_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
FILES="$RECIPE_DIR/files.tsv"
HELPER="$RECIPE_DIR/scripts/capabl.py"
BASE="https://arcticdata.io/metacat/d1/mn/v2"
EML_URL="$BASE/object/doi:10.18739/A2QB9V62J"
EML_SHA256="c343dece4641603d586fa17441dc9b1f59f96c36f18357bc07c0cdbbb7eb40c9"
EML_BYTES=94276
LISTING_URL="$BASE/query/solr/?q=resourceMap:%22resource_map_doi:10.18739/A2QB9V62J%22&fl=id,fileName,size,checksum,checksumAlgorithm,obsoletedBy&rows=1000&wt=json"
HEADER_BYTES=16384
EXPECTED_FILES=63
EXPECTED_HBSR_BYTES=534102016
UA="openzl-public-datasets-capabl-hbsr/1.0"

mkdir -p "$DL/metadata" "$DL/headers" "$DL/hbsr_be" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/cdf3.py"

# --- package metadata (license evidence) and listing -------------------------
eml="$DL/metadata/eml_doi_10.18739_A2QB9V62J.xml"
if [ ! -s "$eml" ] || ! printf '%s  %s\n' "$EML_SHA256" "$eml" | sha256sum --check --status; then
  rm -f "$eml.part"
  curl -fL --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
    --connect-timeout 60 --user-agent "$UA" -o "$eml.part" "$EML_URL"
  mv "$eml.part" "$eml"
fi
[ "$(wc -c < "$eml" | tr -d ' ')" = "$EML_BYTES" ] || { echo "FATAL: EML size mismatch" >&2; exit 1; }
printf '%s  %s\n' "$EML_SHA256" "$eml" | sha256sum --check --status || { echo "FATAL: EML sha256 mismatch" >&2; exit 1; }
python3 -I "$HELPER" check-eml --eml "$eml"

listing="$DL/metadata/solr_listing_A2QB9V62J.json"
curl -fsS -L --retry 5 --retry-delay 5 --retry-all-errors --max-time 300 \
  --user-agent "$UA" -o "$listing.part" "$LISTING_URL"
mv "$listing.part" "$listing"
python3 -I "$HELPER" check-listing --files "$FILES" --listing "$listing"

# --- resumable exact byte-range fetch ----------------------------------------
# fetch_range <url> <begin> <nbytes> <out>
# curl cannot combine --range with --continue-at, so resume is manual: each
# attempt requests the remaining range, requires HTTP 206 with a matching
# Content-Range start, and appends whatever valid prefix arrived. A stalled
# transfer (<1 KB/s for 120 s) is cut and resumed; there is no hard time cap.
fetch_range() {
  local url="$1" begin="$2" nbytes="$3" out="$4"
  local part="$out.part" chunk="$out.chunk" hdr="$out.hdr"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$nbytes" ]; then
    echo "cache_hit $(basename "$out")"
    return 0
  fi
  rm -f "$out"
  local attempt have start end code
  for attempt in $(seq 1 15); do
    have=0
    [ -f "$part" ] && have="$(wc -c < "$part" | tr -d ' ')"
    if [ "$have" -gt "$nbytes" ]; then rm -f "$part"; have=0; fi
    [ "$have" = "$nbytes" ] && break
    start=$((begin + have))
    end=$((begin + nbytes - 1))
    rm -f "$chunk" "$hdr"
    code="$(curl -sS -L --retry 5 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --user-agent "$UA" -r "$start-$end" -D "$hdr" -o "$chunk" -w '%{http_code}' "$url")" || true
    if [ "$code" = "206" ] && grep -qiE "^content-range: bytes $start-$end/" "$hdr"; then
      [ -s "$chunk" ] && cat "$chunk" >> "$part"
    else
      echo "attempt=$attempt range=$start-$end http=$code (no usable data)" >&2
      sleep 5
    fi
  done
  rm -f "$chunk" "$hdr"
  have=0
  [ -f "$part" ] && have="$(wc -c < "$part" | tr -d ' ')"
  if [ "$have" != "$nbytes" ]; then
    echo "FATAL: $(basename "$out") got $have of $nbytes bytes" >&2
    exit 1
  fi
  mv "$part" "$out"
}

# --- per-file header prefix + HBSR span --------------------------------------
sums="$DL/download_manifest.tsv"
printf 'file_name\thbsr_span_sha256\thbsr_span_bytes\n' > "$sums.tmp"
total=0
count=0
while IFS=$'\t' read -r -u 3 file_name object_id file_size file_sha1 n_time hbsr_begin hbsr_nbytes; do
  [ "$file_name" = "file_name" ] && continue
  [ "$hbsr_nbytes" = "$((n_time * 1024 * 8))" ] || { echo "FATAL: $file_name pinned vsize != Time*1024*8" >&2; exit 1; }
  stem="${file_name%.cdf}"
  url="$BASE/object/$object_id"
  fetch_range "$url" 0 "$HEADER_BYTES" "$DL/headers/$stem.header16k.bin"
  python3 -I "$HELPER" check-file --files "$FILES" --downloads "$DL" --file-name "$file_name" --header-only
  fetch_range "$url" "$hbsr_begin" "$hbsr_nbytes" "$DL/hbsr_be/$stem.HBSR.be_f64.bin"
  python3 -I "$HELPER" check-file --files "$FILES" --downloads "$DL" --file-name "$file_name"
  printf '%s\t%s\t%s\n' "$file_name" \
    "$(sha256sum "$DL/hbsr_be/$stem.HBSR.be_f64.bin" | cut -d' ' -f1)" "$hbsr_nbytes" >> "$sums.tmp"
  total=$((total + hbsr_nbytes))
  count=$((count + 1))
done 3< "$FILES"
mv "$sums.tmp" "$sums"

[ "$count" = "$EXPECTED_FILES" ] || { echo "FATAL: expected $EXPECTED_FILES files, processed $count" >&2; exit 1; }
[ "$total" = "$EXPECTED_HBSR_BYTES" ] || { echo "FATAL: HBSR span total $total != $EXPECTED_HBSR_BYTES" >&2; exit 1; }
echo "download_ok files=$count hbsr_span_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
