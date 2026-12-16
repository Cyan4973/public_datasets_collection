#!/usr/bin/env bash
# Fetch the single pinned gnomAD v2.1 exomes per-base coverage summary
# (BGZF-compressed TSV, GRCh37, 1,688,344,712 bytes) from the public AWS Open
# Data bucket. Resumable (.part + curl -C -), stall-based abort, no hard
# total-time cap. Rejects: wrong remote size/ETag, wrong local size, any BGZF
# member failing its CRC (gzip -t), a missing BGZF EOF block, a header that is
# not exactly chrom,pos,mean,median,over_1..over_100, and (once pinned) a
# sha256 mismatch.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gnomad_v21_exomes_coverage_median_depth_u8"
URL="https://gnomad-public-us-east-1.s3.amazonaws.com/release/2.1/coverage/exomes/gnomad.exomes.coverage.summary.tsv.bgz"
OBJECT_BYTES=1688344712
OBJECT_ETAG='"2b1e7c859a3b220de421a4b59f12e839-101"'
# sha256 of the full object, pinned from the first driver download (2026-12-16).
PINNED_SHA256="8fe82dba142d11efa42c63876c0f0bf6d44c1b569f52de5135bbdb8fa50755cd"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
OUT="$DOWNLOAD_DIR/gnomad.exomes.coverage.summary.tsv.bgz"
HELPER="$RECIPE_DIR/scripts/gnomad_cov.py"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID url=$URL"

size_of() { stat -c %s "$1"; }

# Release identity: remote size and S3 ETag must equal the pinned values.
head_out="$(curl --fail --silent --show-error --head --location --retry 5 --retry-delay 3 \
    --retry-all-errors --max-time 60 -A "$UA" "$URL" | tr -d '\r')"
remote_len="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
remote_etag="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="etag:"{v=$2} END{print v}')"
if [ "$remote_len" != "$OBJECT_BYTES" ] || [ "$remote_etag" != "$OBJECT_ETAG" ]; then
  echo "FATAL: remote size/etag '$remote_len' $remote_etag != pinned $OBJECT_BYTES $OBJECT_ETAG"
  exit 1
fi
echo "object_ok bytes=$remote_len etag=$remote_etag"

if [ -s "$OUT" ] && [ "$(size_of "$OUT")" -eq "$OBJECT_BYTES" ]; then
  echo "cache_hit $(basename "$OUT")"
else
  rm -f "$OUT"
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    if curl --fail --location --silent --show-error -C - \
         --retry 10 --retry-delay 5 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
         -A "$UA" -o "$OUT.part" "$URL"; then
      break
    fi
    have="$( [ -f "$OUT.part" ] && size_of "$OUT.part" || echo 0)"
    echo "WARN: curl attempt $attempt failed (have=$have bytes); resuming"
    if [ "$have" -ge "$OBJECT_BYTES" ]; then break; fi
    if [ "$attempt" -ge 20 ]; then echo "FATAL: giving up after $attempt attempts"; exit 1; fi
    sleep 10
  done
  got="$(size_of "$OUT.part")"
  if [ "$got" -ne "$OBJECT_BYTES" ]; then
    echo "FATAL: downloaded $got bytes, expected $OBJECT_BYTES; removing partial file"
    rm -f "$OUT.part"; exit 1
  fi
  mv "$OUT.part" "$OUT"
  echo "fetched $(basename "$OUT") bytes=$got"
fi

# Semantic validation.
if ! python3 -I "$HELPER" check-download "$OUT"; then
  echo "FATAL: payload is not the expected coverage summary TSV; removing"
  rm -f "$OUT"; exit 1
fi
echo "gzip_integrity_check start"
if ! gzip -t "$OUT" 2>/dev/null; then
  echo "FATAL: gzip -t failed (corrupt BGZF member); removing"
  rm -f "$OUT"; exit 1
fi
echo "gzip_integrity_ok"
sum="$(sha256sum "$OUT" | cut -c1-64)"
printf '%s  %s\n' "$sum" "$(basename "$OUT")" > "$DOWNLOAD_DIR/SHA256SUMS"
if [ -n "$PINNED_SHA256" ] && [ "$sum" != "$PINNED_SHA256" ]; then
  echo "FATAL: sha256 $sum != pinned $PINNED_SHA256"; exit 1
fi
echo "sha256=$sum pinned=${PINNED_SHA256:-<not yet pinned>}"
echo "total_download_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
