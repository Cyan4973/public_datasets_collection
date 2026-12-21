#!/usr/bin/env bash
# Fetch the 109 pinned .las member spans (ZIP local header + raw-deflate data)
# from 18 NOAA NODD SCuBA regional yearly zips by HTTP range request; the
# 1-11 GB zips are never downloaded whole.
#  1. one-byte liveness GET;
#  2. HEAD every source zip and require the pinned Content-Length and S3 ETag
#     (so the pinned local-header offsets are still valid);
#  3. range-GET [local_header_offset, data_offset + compressed_size) per member
#     into spans/<sample_id>.span, resuming partial files by requesting only
#     the missing tail (no curl-internal retries on a stream, so no duplicate
#     bytes), with a stall-based speed limit and a --max-filesize guard against
#     servers that ignore Range;
#  4. python validation: local header + name, inflate, size and CRC32 against
#     the central-directory pins, LAS 1.4 / PDRF 6 / 50-byte records, and the
#     ATL03 delta_time signature (granule time window, 1e-4 s pulse lattice).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_scuba_icesat2_atl03_photon_delta_time_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SPAN_DIR="$DOWNLOAD_DIR/spans"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
BASE_URL="https://noaa-nos-scuba-icesat2-pds.s3.amazonaws.com"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
EXPECTED_SPANS=109
MAX_ATTEMPTS=12

mkdir -p "$SPAN_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

n_rows="$(awk 'NR>1 && NF' "$SOURCES" | wc -l)"
if [[ "$n_rows" != "$EXPECTED_SPANS" ]]; then
  echo "sources.tsv has $n_rows rows, expected $EXPECTED_SPANS" >&2
  exit 1
fi

# 1. Liveness.
first_zip="$(awk -F'\t' 'NR==2 {print $2}' "$SOURCES")"
curl -fsSL --max-time 60 --retry 3 --retry-delay 5 -r 0-0 -o /dev/null \
  --user-agent "$UA" "$BASE_URL/$first_zip"
echo "liveness ok"

# 2. Pin check of every source zip (size + S3 ETag).
while IFS=$'\t' read -r zip_key zip_size zip_etag; do
  hdr="$(curl -fsSIL --max-time 60 --retry 5 --retry-delay 5 --user-agent "$UA" "$BASE_URL/$zip_key" | tr -d '\r')"
  len="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-length:" {v=$2} END {print v}')"
  etag="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="etag:" {v=$2} END {print v}' | tr -d '"')"
  if [[ "$len" != "$zip_size" || "$etag" != "$zip_etag" ]]; then
    echo "zip pin mismatch $zip_key: size=$len etag=$etag expected size=$zip_size etag=$zip_etag" >&2
    exit 1
  fi
  echo "zip ok $zip_key size=$zip_size etag=$zip_etag"
done < <(awk -F'\t' 'NR>1 && NF {print $2"\t"$3"\t"$4}' "$SOURCES" | sort -u)

# 3. Ranged member fetches.
fetch_span() {
  # fetch_span <zip_key> <start> <end_inclusive> <target>
  local zip_key="$1" start="$2" end="$3" target="$4"
  local need=$((end - start + 1)) have attempt=0
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$need" ]]; then
    echo "cache_hit bytes=$need file=$(basename "$target")"
    return 0
  fi
  rm -f "$target"
  touch "$target.part"
  have="$(stat -c %s "$target.part")"
  if (( have > need )); then
    rm -f "$target.part"; touch "$target.part"; have=0
  fi
  while (( have < need )); do
    attempt=$((attempt + 1))
    if (( attempt > MAX_ATTEMPTS )); then
      echo "giving up on $(basename "$target") after $MAX_ATTEMPTS attempts (have=$have need=$need)" >&2
      return 1
    fi
    rm -f "$target.chunk"
    if ! curl -fsS --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        --max-filesize $((need - have + 1)) --user-agent "$UA" \
        -r "$((start + have))-$end" -o "$target.chunk" "$BASE_URL/$zip_key"; then
      echo "attempt $attempt failed for $(basename "$target"); resuming" >&2
      sleep 5
    fi
    if [[ -f "$target.chunk" ]]; then
      cat "$target.chunk" >> "$target.part"
      rm -f "$target.chunk"
    fi
    have="$(stat -c %s "$target.part")"
    if (( have > need )); then
      echo "overlong span $(basename "$target") ($have > $need); server ignored Range?" >&2
      rm -f "$target.part"
      return 1
    fi
  done
  mv "$target.part" "$target"
  echo "fetched bytes=$need file=$(basename "$target")"
}

total=0
i=0
while IFS=$'\t' read -r sid zip_key zip_size zip_etag member lho doff csize usize crc; do
  i=$((i + 1))
  end=$((doff + csize - 1))
  echo "[$i/$EXPECTED_SPANS] $sid <- $zip_key range $lho-$end"
  fetch_span "$zip_key" "$lho" "$end" "$SPAN_DIR/$sid.span"
  total=$((total + end - lho + 1))
done < <(awk 'NR>1 && NF' "$SOURCES")
echo "span bytes total=$total"

# 4. Semantic validation of every span.
python3 -I "$RECIPE_DIR/scripts/scuba.py" validate --download-dir "$DOWNLOAD_DIR" --sources "$SOURCES"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
