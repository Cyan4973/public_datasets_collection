#!/usr/bin/env bash
# Download a pinned byte prefix of the S-BIAD2088 AFM.tar.gz (7,835,578,594
# bytes, single gzip stream, no per-member access) plus the study JSON.
# The prefix is fetched in ETag/Content-Range-validated 64 MiB range chunks
# appended to a .part file, so re-runs resume. The completed prefix is then
# validated semantically: gzip stream, GNU tar, first JPK QI map pinned by
# name and size, and at least MIN_COMPLETE_QI complete .jpk-qi-data members.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="bia_sbiad2088_jpk_qi_afm_vdeflection_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/fetch_check.py"

BASE="https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/088/S-BIAD2088"
ARCHIVE_URL="$BASE/Files/Thappeta_2025_1/AFM.tar.gz"
ARCHIVE_SIZE=7835578594
ARCHIVE_ETAG='"1d30970e2-64ccb0fe4f840"'    # Last-Modified: Thu, 12 Mar 2026 03:08:09 GMT
PREFIX_BYTES=2800000000                     # bytes [0, 2.8e9) of the gzip stream
PREFIX_SHA256="b6236e28c523c904e3736aed5c3a501c557d8adb5feca8fc9557075d32713d0e"  # pinned 2026-12-21 (first driver download)
MIN_COMPLETE_QI=25                          # realized: 54 members, 25 complete .jpk-qi-data
CHUNK_BYTES=$((64 * 1024 * 1024))
MAX_CHUNK_ATTEMPTS=30
UA="openzl-public-datasets-bia-jpkqi/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID prefix_bytes=$PREFIX_BYTES"

# 1. Study JSON (license / accession / AFM-QI section evidence).
study="$DOWNLOAD_DIR/S-BIAD2088.json"
ok=0
for attempt in $(seq 1 12); do
  if curl --fail --silent --show-error --location --user-agent "$UA" --max-time 300 \
      --max-filesize 20000000 --output "$study.part" "$BASE/S-BIAD2088.json" \
    && python3 -I "$HELPER" study "$study.part"; then
    mv "$study.part" "$study"; ok=1; break
  fi
  echo "retry study_json attempt=$attempt"
  sleep $((attempt * 10))
done
[ "$ok" = 1 ] || { echo "FATAL: could not fetch/validate study JSON" >&2; exit 1; }

# 2. Prefix of AFM.tar.gz in validated range chunks.
out="$DOWNLOAD_DIR/AFM.tar.gz.prefix"
part="$out.part"
if [ -s "$out" ] && [ "$(stat -c %s "$out")" = "$PREFIX_BYTES" ]; then
  echo "cache_hit prefix=$out"
else
  touch "$part"
  have="$(stat -c %s "$part")"
  if [ "$have" -gt "$PREFIX_BYTES" ]; then rm -f "$part"; touch "$part"; have=0; fi
  while [ "$have" -lt "$PREFIX_BYTES" ]; do
    start=$have
    want=$((PREFIX_BYTES - have)); [ "$want" -gt "$CHUNK_BYTES" ] && want=$CHUNK_BYTES
    end=$((start + want - 1))
    chunk="$part.chunk"
    ok=0
    for attempt in $(seq 1 "$MAX_CHUNK_ATTEMPTS"); do
      rm -f "$chunk" "$chunk.headers"
      if curl --fail --silent --show-error --location --user-agent "$UA" \
          --retry 5 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 \
          --range "$start-$end" --dump-header "$chunk.headers" --output "$chunk" "$ARCHIVE_URL" \
        && [ "$(stat -c %s "$chunk")" = "$want" ] \
        && python3 -I "$HELPER" range "$chunk.headers" "$start" "$end" "$ARCHIVE_SIZE" "$ARCHIVE_ETAG"; then
        ok=1
        break
      fi
      echo "retry chunk $start-$end attempt=$attempt"
      sleep $(( attempt < 6 ? attempt * 10 : 60 ))
    done
    if [ "$ok" != 1 ]; then
      echo "FATAL: chunk $start-$end failed after $MAX_CHUNK_ATTEMPTS attempts" >&2
      exit 1
    fi
    cat "$chunk" >> "$part"
    rm -f "$chunk" "$chunk.headers"
    have="$(stat -c %s "$part")"
    echo "progress $have/$PREFIX_BYTES"
  done
  mv "$part" "$out"
fi

# 3. Integrity and semantic validation of the prefix.
actual_sha="$(sha256sum "$out" | cut -d' ' -f1)"
echo "prefix_sha256=$actual_sha"
if [ -n "$PREFIX_SHA256" ] && [ "$actual_sha" != "$PREFIX_SHA256" ]; then
  echo "FATAL: prefix SHA-256 $actual_sha != pinned $PREFIX_SHA256" >&2
  exit 1
fi
printf '%s  %s\n' "$actual_sha" "$(basename "$out")" > "$out.sha256"
python3 -I "$RECIPE_DIR/scripts/list_prefix.py" "$out" "$DOWNLOAD_DIR/prefix_members.tsv" "$MIN_COMPLETE_QI"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
