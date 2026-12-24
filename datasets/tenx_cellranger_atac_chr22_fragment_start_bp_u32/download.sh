#!/usr/bin/env bash
# Fetch, for each of the 14 pinned human 10x Cell Ranger ATAC 2.x / ARC 2.0.0
# fragment files: the tabix index (.tbi) and ONE byte range holding the
# contiguous chr21 + chr22 BGZF blocks. Whole fragment files (0.1-3.5 GB) are
# never fetched. Also fetches the Wayback id_ snapshots of the dataset pages
# that carry the CC BY 4.0 statement.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tenx_cellranger_atac_chr22_fragment_start_bp_u32"
CDN="https://cf.10xgenomics.com/samples"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-tenx-atac-fragments/1.0"
HELPER="$RECIPE_DIR/scripts/frag.py"
DATASETS="$RECIPE_DIR/scripts/datasets.tsv"
PAGES="$RECIPE_DIR/scripts/pages.tsv"

mkdir -p "$DOWNLOAD_DIR/pages" "$DOWNLOAD_DIR/tbi" "$DOWNLOAD_DIR/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$HELPER" selftest

# ---------------------------------------------------------------- license pages
while IFS=$'\t' read -r ds ts slug sha; do
  case "$ds" in ''|'#'*) continue ;; esac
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
    echo "WARN: page snapshot sha256 differs dataset=$ds expected=$sha actual=$actual (content check still enforced)"
  fi
done < "$PAGES"
python3 -I "$HELPER" check-pages --datasets "$DATASETS" --pages "$PAGES" --pages-dir "$DOWNLOAD_DIR/pages"

# ---------------------------------------------------------------- byte ranges
fetch_range() {
  # Resumable fixed byte range [start, end] of $url into $out (via $out.part).
  local url="$1" out="$2" start="$3" end="$4"
  local n=$((end - start + 1)) part="$out.part" chunk="$out.chunk" have code attempt=0 got
  while :; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -eq "$n" ]; then break; fi
    if [ "$have" -gt "$n" ]; then echo "FATAL: $part larger than range ($have > $n)"; exit 1; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 40 ]; then echo "FATAL: too many attempts for $url"; exit 1; fi
    rm -f "$chunk"
    code="$(curl --silent --show-error --location --retry 10 --retry-delay 5 \
      --range "$((start + have))-$end" --speed-limit 1024 --speed-time 120 \
      --connect-timeout 60 --user-agent "$UA" --output "$chunk" \
      --write-out '%{http_code}' "$url" || true)"
    if [ "$code" != "206" ]; then
      echo "WARN: http_code=$code for range $((start + have))-$end (attempt $attempt); retrying"
      rm -f "$chunk"
      sleep 10
      continue
    fi
    if [ -f "$chunk" ]; then
      got="$(stat -c %s "$chunk")"
      if [ $((have + got)) -gt "$n" ]; then echo "FATAL: server returned more than requested"; exit 1; fi
      cat "$chunk" >> "$part"
      rm -f "$chunk"
      echo "  range $((start + have))-$end appended=$got"
    fi
  done
  mv "$part" "$out"
}

SUMS="$LOG_DIR/range_sha256.tsv"
: > "$SUMS.tmp"
while IFS=$'\t' read -r ds cdn_path pipeline osize etag tsize tmd5 rstart rend rsha; do
  case "$ds" in ''|'#'*) continue ;; esac
  url="$CDN/$cdn_path"
  # Object identity: total size and ETag must match the pinned object, so the
  # tabix offsets and the pinned byte range stay valid.
  hdr="$(curl --silent --show-error --location --range 0-0 --max-time 60 --retry 5 \
    --retry-delay 5 --retry-all-errors --user-agent "$UA" --dump-header - --output /dev/null "$url" | tr -d '\r')"
  total="$(printf '%s\n' "$hdr" | sed -n 's#^[Cc]ontent-[Rr]ange: bytes 0-0/\([0-9]*\)$#\1#p' | tail -1)"
  got_etag="$(printf '%s\n' "$hdr" | sed -n 's#^[Ee][Tt]ag: "\(.*\)"$#\1#p' | tail -1)"
  if [ "$total" != "$osize" ] || [ "$got_etag" != "$etag" ]; then
    echo "FATAL: object identity mismatch dataset=$ds size=$total (pinned $osize) etag=$got_etag (pinned $etag)"
    exit 1
  fi

  tbi="$DOWNLOAD_DIR/tbi/$(basename "$cdn_path").tbi"
  if [ ! -s "$tbi" ] || [ "$(md5sum "$tbi" | cut -d' ' -f1)" != "$tmd5" ]; then
    curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --max-time 600 --user-agent "$UA" --output "$tbi.part" "$url.tbi"
    mv "$tbi.part" "$tbi"
  fi
  python3 -I "$HELPER" check-tbi --datasets "$DATASETS" --dataset "$ds" --tbi "$tbi"

  out="$DOWNLOAD_DIR/ranges/$ds.chr21_chr22.bgzf"
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" -eq $((rend - rstart + 1)) ]; then
    echo "cache_hit dataset=$ds"
  else
    echo "fetching dataset=$ds bytes=$rstart-$rend ($((rend - rstart + 1)) of $osize)"
    fetch_range "$url" "$out" "$rstart" "$rend"
  fi
  if ! python3 -I "$HELPER" check-range --datasets "$DATASETS" --dataset "$ds" --tbi "$tbi" --range "$out"; then
    echo "FATAL: invalid range for dataset=$ds; removing it so a re-run refetches"
    rm -f "$out"
    exit 1
  fi
  printf '%s\t%s\n' "$ds" "$(sha256sum "$out" | cut -d' ' -f1)" >> "$SUMS.tmp"
done < "$DATASETS"
mv "$SUMS.tmp" "$SUMS"

echo "[$(date -Is)] download done dataset=$DATASET_ID (range sha256 values in $SUMS)"
