#!/usr/bin/env bash
# Fetch 42 pinned EmberGen GroundExplosion VDB frames (plus LICENSE.txt and
# README.txt) from the CC0 GroundExplosionVDB.zip on MediaFire, member by
# member via HTTP byte ranges. The whole 694 MB zip is never downloaded.
#
# MediaFire direct links (downloadNNNN.mediafire.com/<token>/...) expire, so
# the public /file/ page is scraped again on every run. A Cloudflare
# "Just a moment" page is treated as transient: back off and retry, then exit
# with status 75. Never try to get around it.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jangafx_embergen_vdb_smoke_density_leaf_values_f16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TMP="$DL/tmp"
MEMBERS="$RECIPE_DIR/scripts/members.tsv"
CHECK="$RECIPE_DIR/scripts/dl_check.py"

LANDING_URL="https://jangafx.com/software/embergen/download/free-vdb-animations"
QUICK_KEY="vm64xg0vta64qgl"
ZIP_NAME="GroundExplosionVDB.zip"
ZIP_SIZE=694118838
TAIL_START=$((ZIP_SIZE - 65536))
PAGE_URL="https://www.mediafire.com/file/$QUICK_KEY/$ZIP_NAME/file"
INFO_URL="https://www.mediafire.com/api/1.5/file/get_info.php?quick_key=$QUICK_KEY&response_format=json"
UA="Mozilla/5.0 (X11; Linux x86_64) openzl-public-datasets/1.0"

mkdir -p "$DL/ground_explosion_VDB" "$LOG_DIR" "$TMP"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # url output
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 120 --max-filesize 20000000 --user-agent "$UA" --output "$2" "$1"
}

# 1. License evidence and object identity (both unchallenged).
small_get "$LANDING_URL" "$DL/landing.html"
python3 -I "$CHECK" landing "$DL/landing.html"
small_get "$INFO_URL" "$DL/get_info.json"
python3 -I "$CHECK" info "$DL/get_info.json"

# 2. Resolve the expiring direct link from the public file page.
DIRECT_URL=""
resolve_link() {
  local attempt delay result
  delay=30
  for attempt in 1 2 3 4 5 6; do
    rm -f "$TMP/page.html"
    if curl --silent --show-error --location --max-time 60 --user-agent "$UA" \
        --output "$TMP/page.html" "$PAGE_URL"; then
      result="$(python3 -I "$CHECK" link "$TMP/page.html")"
    else
      result="CURLFAIL"
    fi
    case "$result" in
      https://*) DIRECT_URL="$result"; echo "resolved direct link (attempt $attempt): ${DIRECT_URL%%/$QUICK_KEY/*}/<token>/$QUICK_KEY/$ZIP_NAME"; return 0 ;;
    esac
    echo "link resolution attempt $attempt: $result; sleeping ${delay}s"
    sleep "$delay"
    delay=$((delay * 2))
  done
  echo "TRANSIENT: MediaFire file page did not yield a direct link (Cloudflare challenge or layout change); retry later" >&2
  exit 75
}
resolve_link

range_get() {  # start end output headers
  curl --fail --silent --show-error --retry 5 --retry-delay 5 \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
    --range "$1-$2" --dump-header "$4" --output "$3" "$DIRECT_URL"
}

# 3. Central directory: tail range, pinned SHA-256, pinned member table.
if ! range_get "$TAIL_START" "$((ZIP_SIZE - 1))" "$TMP/tail.bin" "$TMP/tail.headers"; then
  sleep 10; resolve_link
  range_get "$TAIL_START" "$((ZIP_SIZE - 1))" "$TMP/tail.bin" "$TMP/tail.headers"
fi
python3 -I "$CHECK" tail "$TMP/tail.bin" "$TMP/tail.headers" "$MEMBERS"
cp "$TMP/tail.bin" "$DL/zip_tail_64k.bin"

# 4. Members by exact local-header-to-next-entry range; inflate, CRC32, VDB checks.
n_ok=0; n_cached=0
while IFS=$'\t' read -r -u 3 name crc cs us start end; do
  case "$name" in "#"*|"") continue ;; esac
  base="$(basename "$name")"
  case "$base" in
    *.vdb) out="$DL/ground_explosion_VDB/$base" ;;
    *) out="$DL/$base" ;;
  esac
  if [ -s "$out" ] && [ "$(python3 -I "$CHECK" cached "$out" "$MEMBERS" "$name")" = "OK" ]; then
    n_cached=$((n_cached + 1)); continue
  fi
  rng="$TMP/$base.range"; hdr="$TMP/$base.headers"
  rm -f "$rng" "$hdr" "$out.part"
  if ! range_get "$start" "$end" "$rng" "$hdr"; then
    echo "range fetch failed for $base; re-resolving link"
    sleep 10; resolve_link
    rm -f "$rng" "$hdr"
    range_get "$start" "$end" "$rng" "$hdr"
  fi
  python3 -I "$CHECK" member "$rng" "$hdr" "$out.part" "$MEMBERS" "$name"
  mv "$out.part" "$out"
  rm -f "$rng" "$hdr"
  n_ok=$((n_ok + 1))
  sleep 1
done 3< "$MEMBERS"

expected="$(grep -vc '^#' "$MEMBERS")"
n_vdb="$(find "$DL/ground_explosion_VDB" -maxdepth 1 -name '*.vdb' -type f | wc -l)"
n_txt="$(find "$DL" -maxdepth 1 \( -name LICENSE.txt -o -name README.txt \) -type f | wc -l)"
present=$((n_vdb + n_txt))
if [ "$present" != "$expected" ]; then
  echo "FATAL: expected $expected members, found $present" >&2
  exit 1
fi
rm -rf "$TMP"
echo "[$(date -Is)] download done dataset=$DATASET_ID fetched=$n_ok cached=$n_cached members=$present"
