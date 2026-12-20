#!/usr/bin/env bash
# Download the ONS "Geração por Usina em Base Horária" (geracao_usina_2_ho)
# resources for ons_brazil_geracao_usina_hourly_generation_kw_i32:
#   * 48 monthly parquet files GERACAO_USINA-2_2022_01 .. 2025_12 (sources.tsv,
#     each pinned by size and MD5 = its single-part S3 ETag), 212,988,986 bytes
#   * the 2025_02 semicolon CSV (61,307,068 bytes, pinned by size and S3 ETag),
#     used only by verify.sh as an independent cross-serialization check
#   * the JSON data dictionary (1,508 bytes, pinned by size and MD5)
# Total 274,297,562 bytes. Public anonymous S3 bucket ons-aws-prod-opendata.
#
# ONS states the data "fazem parte de um processo de consistência recorrente
# e, portanto, podem ser atualizados após a sua publicação" (may be revised
# after publication). A pinned file whose size/MD5 changed upstream is a hard
# error; set ONS_ACCEPT_REVISED=1 to accept a revised object after the same
# semantic validation (its new hashes are logged in observed_sources.tsv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ons_brazil_geracao_usina_hourly_generation_kw_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
VALIDATOR="$RECIPE_DIR/scripts/validate_download.py"
BASE="https://ons-aws-prod-opendata.s3.amazonaws.com"
UA="openzl-public-datasets-ons/1.0"
ACCEPT_REVISED="${ONS_ACCEPT_REVISED:-0}"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

OBSERVED="$LOG_DIR/observed_sources.tsv"
printf 'resource\tfile\tstatus\tvalidation\n' > "$OBSERVED.tmp"

field() { sed -n "s/.* $1=\([^ ]*\).*/\1/p" <<<"$2"; }

# fetch_one <resource-id> <key> <size> <md5-or-empty> <etag> <validator args...>
fetch_one() {
  local rid="$1" key="$2" size="$3" md5="$4" etag="$5"
  shift 5
  local name out url line status got_size got_md5 got_etag
  name="$(basename "$key")"
  out="$DOWNLOAD_DIR/$name"
  url="$BASE/$key"
  status="cache_hit"

  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$out" "$out.part" "$out.headers"
  fi
  if [ -s "$out" ] && { [ "$(stat -c %s "$out")" = "$size" ] || [ "$ACCEPT_REVISED" = "1" ]; }; then
    status="cache_hit"
  else
    status="downloaded"
    rm -f "$out"
    # liveness: one-byte range GET
    if ! curl -sSfL --max-time 60 --retry 5 --retry-delay 5 --retry-all-errors \
        -r 0-0 -o /dev/null --user-agent "$UA" "$url"; then
      echo "FATAL: $url is not reachable" >&2
      exit 1
    fi
    if [ -s "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ] && [ "$ACCEPT_REVISED" != "1" ]; then
      rm -f "$out.part"   # stale partial larger than the pinned object
    fi
    if [ -s "$out.part" ] && [ "$(stat -c %s "$out.part")" = "$size" ]; then
      echo "partial file $name.part already complete; validating"
    else
      echo "[$(date -Is)] fetching $url ($size bytes)"
      curl -fL --no-progress-meter -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 200000000 \
        --user-agent "$UA" --dump-header "$out.headers" --output "$out.part" "$url"
    fi
    got_etag=""
    if [ -f "$out.headers" ]; then
      got_etag="$(tr -d '\r' < "$out.headers" | sed -n 's/^[Ee][Tt]ag: *"\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' | tail -1)"
    fi
    if [ -n "$got_etag" ] && [ "$got_etag" != "$etag" ]; then
      if [ "$ACCEPT_REVISED" != "1" ]; then
        rm -f "$out.part" "$out.headers"
        echo "FATAL: $name ETag $got_etag != pinned $etag (upstream revision?); set ONS_ACCEPT_REVISED=1 to accept a revised object" >&2
        exit 1
      fi
      echo "WARNING: $name ETag $got_etag != pinned $etag; accepting revised object (ONS_ACCEPT_REVISED=1)"
      status="downloaded_revised"
    fi
    mv "$out.part" "$out"
  fi

  line="$(python3 -I "$VALIDATOR" "$@" "$out")" || {
    echo "FATAL: $name failed semantic validation; removing it" >&2
    rm -f "$out"
    exit 1
  }
  got_size="$(field bytes "$line")"
  got_md5="$(field md5 "$line")"
  if [ "$got_size" != "$size" ] || { [ -n "$md5" ] && [ "$got_md5" != "$md5" ]; }; then
    if [ "$ACCEPT_REVISED" != "1" ]; then
      echo "FATAL: $name size/md5 $got_size/$got_md5 != pinned $size/${md5:-<etag-only>}; removing it" >&2
      rm -f "$out"
      exit 1
    fi
    echo "WARNING: $name differs from the pinned size/md5; kept because ONS_ACCEPT_REVISED=1"
    status="${status}_revised"
  fi
  echo "$status $rid $line"
  printf '%s\t%s\t%s\t%s\n' "$rid" "$name" "$status" "$line" >> "$OBSERVED.tmp"
}

# data dictionary
fetch_one dictionary "dataset/geracao_usina_2_ho/DicionarioDados_GeracaoPorUsina.json" 1508 \
  691af9e36432830f3faf54a67da48bd3 691af9e36432830f3faf54a67da48bd3 dictionary

# 48 monthly parquet files
n=0
while IFS=$'\t' read -r month key size md5 lastmod; do
  [ "$month" = "month" ] && continue
  [ -n "$month" ] || continue
  fetch_one "parquet_$month" "$key" "$size" "$md5" "$md5" parquet --month "$month" < /dev/null
  n=$((n + 1))
done < "$SOURCES"
if [ "$n" != "48" ]; then
  echo "FATAL: sources.tsv listed $n monthly files, expected 48" >&2
  exit 1
fi

# cross-check CSV (multipart upload: ETag is not an MD5, so size + ETag pin)
fetch_one csv_2025_02 "dataset/geracao_usina_2_ho/GERACAO_USINA-2_2025_02.csv" 61307068 \
  "" "01902baf1181d2346acb86e83bce8534-12" csv --month 2025_02

mv "$OBSERVED.tmp" "$OBSERVED"
total="$(du -cb "$DOWNLOAD_DIR"/*.parquet "$DOWNLOAD_DIR"/*.csv "$DOWNLOAD_DIR"/*.json | tail -1 | cut -f1)"
echo "files=$((n + 2)) total_bytes=$total observed=$OBSERVED"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
