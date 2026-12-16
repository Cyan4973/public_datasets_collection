#!/usr/bin/env bash
# Fetch a fixed, pinned byte-range prefix of each pinned Xenium Onboard 1.0.2
# transcripts.csv.gz, plus the Wayback snapshots of the dataset pages that
# carry the CC BY 4.0 statement. Never fetches whole transcript files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tenx_xenium_v1_transcript_qv_f32"
BASE_URL="https://cf.10xgenomics.com/samples/xenium/1.0.2"
PREFIX_BYTES=150000000
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-xenium-qv/1.0"
HELPER="$RECIPE_DIR/scripts/xenium_qv.py"

mkdir -p "$DOWNLOAD_DIR/prefixes" "$DOWNLOAD_DIR/pages" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID prefix_bytes=$PREFIX_BYTES"

# ---------------------------------------------------------------- license pages
while IFS=$'\t' read -r slug ts sha; do
  case "$slug" in ''|'#'*) continue ;; esac
  out="$DOWNLOAD_DIR/pages/$slug.html"
  if [ ! -s "$out" ]; then
    curl --fail --silent --show-error --location --retry 6 --retry-delay 10 \
      --retry-all-errors --max-time 180 --max-filesize 5000000 \
      --user-agent "$UA" --output "$out.part" \
      "http://web.archive.org/web/${ts}id_/https://www.10xgenomics.com/datasets/$slug"
    mv "$out.part" "$out"
  fi
  actual="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$actual" != "$sha" ]; then
    echo "WARN: page snapshot sha256 differs slug=$slug expected=$sha actual=$actual (content check still enforced)"
  fi
done < "$RECIPE_DIR/scripts/pages.tsv"
python3 -I "$HELPER" check-pages --runs "$RECIPE_DIR/scripts/runs.tsv" --pages-dir "$DOWNLOAD_DIR/pages"

# ---------------------------------------------------------------- prefixes
fetch_prefix() {
  local url="$1" out="$2" n="$3"
  local part="$out.part" chunk="$out.chunk" have code attempt=0
  while :; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -eq "$n" ]; then break; fi
    if [ "$have" -gt "$n" ]; then echo "FATAL: $part larger than prefix ($have > $n)"; exit 1; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 30 ]; then echo "FATAL: too many attempts for $url"; exit 1; fi
    rm -f "$chunk"
    code="$(curl --silent --show-error --location --range "$have-$((n - 1))" \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --user-agent "$UA" --output "$chunk" --write-out '%{http_code}' "$url" || true)"
    if [ "$code" != "206" ]; then
      echo "WARN: http_code=$code for range $have-$((n - 1)) (attempt $attempt); retrying"
      rm -f "$chunk"
      sleep 10
      continue
    fi
    if [ -f "$chunk" ]; then
      local got; got="$(stat -c %s "$chunk")"
      if [ $((have + got)) -gt "$n" ]; then echo "FATAL: server returned more than requested"; exit 1; fi
      cat "$chunk" >> "$part"
      rm -f "$chunk"
      echo "  range $have-$((n - 1)) appended=$got"
    fi
  done
  mv "$part" "$out"
}

while IFS=$'\t' read -r run slug full etag psha; do
  case "$run" in ''|'#'*) continue ;; esac
  url="$BASE_URL/$run/${run}_transcripts.csv.gz"
  out="$DOWNLOAD_DIR/prefixes/${run}_transcripts.csv.gz.prefix"
  # Object identity: total size and ETag must match the pinned object, so the
  # fixed byte prefix is reproducible.
  hdr="$(curl --silent --show-error --location --range 0-0 --max-time 60 --retry 5 \
    --retry-delay 5 --retry-all-errors --user-agent "$UA" --dump-header - --output /dev/null "$url" | tr -d '\r')"
  total="$(printf '%s\n' "$hdr" | sed -n 's#^[Cc]ontent-[Rr]ange: bytes 0-0/\([0-9]*\)$#\1#p' | tail -1)"
  got_etag="$(printf '%s\n' "$hdr" | sed -n 's#^[Ee][Tt]ag: "\(.*\)"$#\1#p' | tail -1)"
  if [ "$total" != "$full" ] || [ "$got_etag" != "$etag" ]; then
    echo "FATAL: object identity mismatch run=$run size=$total (pinned $full) etag=$got_etag (pinned $etag)"
    exit 1
  fi
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" -eq "$PREFIX_BYTES" ]; then
    echo "cache_hit run=$run"
  else
    echo "fetching run=$run bytes=0-$((PREFIX_BYTES - 1)) of $full"
    fetch_prefix "$url" "$out" "$PREFIX_BYTES"
  fi
  python3 -I "$HELPER" check-prefix --prefix "$out" --prefix-bytes "$PREFIX_BYTES" --expected-sha256 "$psha" --run "$run"
done < "$RECIPE_DIR/scripts/runs.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
