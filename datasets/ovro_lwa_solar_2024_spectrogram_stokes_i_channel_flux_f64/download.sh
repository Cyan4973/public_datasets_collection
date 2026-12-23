#!/usr/bin/env bash
# Fetch, for each of the 334 pinned 2024 OVRO-LWA all-day spectrogram files
# (s3://ovro-lwa-solar/spec_fits/2024/, 2026-02 reprocessing):
#   - the 2880-byte primary FITS header (SHA-256 pinned in sources.tsv),
#   - the 5760-byte SFREQ extension block (header + first 720 channel
#     frequencies; channel 180 frequency bits pinned),
#   - one contiguous Stokes-I row (plane 0, channel 180 = 32.264 MHz):
#     NAXIS1*8 bytes at offset 2880 + 180*NAXIS1*8.
# The S3 listing is refetched first and every pinned key must keep its exact
# Size and ETag. All transfers are exact HTTP 206 byte ranges, resumable,
# stall-bounded with --speed-limit/--speed-time (no hard --max-time).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ovro_lwa_solar_2024_spectrogram_stokes_i_channel_flux_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
HELPER="$RECIPE_DIR/scripts/ovro_spec.py"
BASE="https://ovro-lwa-solar.s3.us-west-2.amazonaws.com"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-10}"

mkdir -p "$DOWNLOAD_DIR/listing" "$DOWNLOAD_DIR/headers" "$DOWNLOAD_DIR/sfreq" "$DOWNLOAD_DIR/rows" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Listing: pinned keys must be unchanged (Size + ETag).
listing="$DOWNLOAD_DIR/listing/spec_fits_2024.xml"
rm -f "$listing.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --connect-timeout 60 --max-time 300 --max-filesize 5000000 \
  --output "$listing.part" "$BASE/?list-type=2&prefix=spec_fits/2024/"
mv "$listing.part" "$listing"
python3 "$HELPER" check-listing --listing "$listing" --sources "$SOURCES"

# fetch_range URL START LENGTH TOTAL OUT
# Resumable exact byte range: each attempt requests only the missing tail,
# must get HTTP 206 with the exact Content-Range, and appends valid bytes.
fetch_range() {
  local url="$1" start="$2" length="$3" total="$4" out="$5"
  local part="$out.part" chunk="$out.chunk" hdr="$out.chunk.headers"
  local end=$((start + length - 1)) attempt=0 have from rc check
  touch "$part"
  while :; do
    have="$(stat -c %s "$part")"
    [ "$have" -eq "$length" ] && break
    if [ "$have" -gt "$length" ]; then
      echo "FATAL: partial $part larger than requested range" >&2
      rm -f "$part"; return 1
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: $out incomplete after $MAX_ATTEMPTS attempts ($have/$length bytes)" >&2
      return 1
    fi
    from=$((start + have))
    rm -f "$chunk" "$hdr"
    set +e
    curl --fail --silent --show-error --location \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((length - have + 65536))" \
      --range "$from-$end" --dump-header "$hdr" --output "$chunk" "$url"
    rc=$?
    python3 "$HELPER" check-range --headers "$hdr" --start "$from" --end "$end" --total "$total"
    check=$?
    set -e
    if [ "$check" -eq 0 ] && [ -f "$chunk" ]; then
      cat "$chunk" >> "$part"
    elif [ "$check" -eq 3 ]; then
      echo "FATAL: HTTP refusal for $url range $from-$end" >&2
      rm -f "$chunk" "$hdr"; return 1
    else
      echo "discarding invalid range reply (curl rc=$rc) for $(basename "$out") attempt=$attempt"
    fi
    rm -f "$chunk" "$hdr"
    if [ "$rc" -ne 0 ] || [ "$check" -ne 0 ]; then
      sleep $((attempt * 5 < 60 ? attempt * 5 : 60))
    fi
  done
  mv "$part" "$out"
}

n=0
while IFS=$'\t' read -r day key size etag lastmod naxis1 hbytes date dobs dend hsha roff rbytes soff rsha; do
  [ "$day" = "day" ] && continue
  [ -n "$day" ] || continue
  n=$((n + 1))
  url="$BASE/$key"

  hdr_out="$DOWNLOAD_DIR/headers/$day.hdr"
  if ! { [ -s "$hdr_out" ] && python3 "$HELPER" check-header --header "$hdr_out" --sources "$SOURCES" --day "$day" 2>/dev/null; }; then
    rm -f "$hdr_out"
    fetch_range "$url" 0 "$hbytes" "$size" "$hdr_out"
    python3 "$HELPER" check-header --header "$hdr_out" --sources "$SOURCES" --day "$day" \
      || { rm -f "$hdr_out"; echo "FATAL: header check failed for $day" >&2; exit 1; }
  fi

  sf_out="$DOWNLOAD_DIR/sfreq/$day.sfreq"
  if ! { [ -s "$sf_out" ] && python3 "$HELPER" check-sfreq --block "$sf_out" --day "$day" >/dev/null 2>&1; }; then
    rm -f "$sf_out"
    fetch_range "$url" "$soff" 5760 "$size" "$sf_out"
    python3 "$HELPER" check-sfreq --block "$sf_out" --day "$day" >/dev/null \
      || { rm -f "$sf_out"; echo "FATAL: SFREQ check failed for $day" >&2; exit 1; }
  fi

  row_out="$DOWNLOAD_DIR/rows/${day}_stokes_i_c180.f64be"
  if [ -s "$row_out" ] && [ "$(stat -c %s "$row_out")" -eq "$rbytes" ] && [ -s "$row_out.sha256" ]; then
    echo "cache_hit $day"
  else
    rm -f "$row_out" "$row_out.sha256"
    fetch_range "$url" "$roff" "$rbytes" "$size" "$row_out"
  fi
  if ! python3 "$HELPER" check-row --row "$row_out" --sources "$SOURCES" --day "$day"; then
    rm -f "$row_out" "$row_out.sha256"
    echo "FATAL: row validation failed for $day; removed so a rerun refetches it" >&2
    exit 1
  fi
  echo "ok $n day=$day naxis1=$naxis1 row_bytes=$rbytes"
done < "$SOURCES"

[ "$(ls "$DOWNLOAD_DIR"/rows/*.f64be | wc -l)" -eq "$n" ] || { echo "FATAL: row count mismatch" >&2; exit 1; }
cat "$DOWNLOAD_DIR"/rows/*.sha256 > "$LOG_DIR/row_sha256.latest.txt"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID rows=$n"
