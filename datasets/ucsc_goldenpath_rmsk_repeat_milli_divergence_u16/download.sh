#!/usr/bin/env bash
# Fetch the 7 pinned UCSC goldenPath rmsk.txt.gz tables, their rmsk.sql schemas
# and bigZips/README.txt rights texts from hgdownload.soe.ucsc.edu only
# (genome.ucsc.edu is behind a captcha; conditions.html is cited in README.md).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_goldenpath_rmsk_repeat_milli_divergence_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ASSEMBLIES="$RECIPE_DIR/scripts/assemblies.tsv"
BASE="https://hgdownload.soe.ucsc.edu/goldenPath"

mkdir -p "$LOG_DIR" "$DOWNLOAD_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() { # url dest
  curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -o "$2.part" "$1"
  [ -s "$2.part" ] || { echo "FATAL: empty $1" >&2; exit 1; }
  mv -f "$2.part" "$2"
}

grep -v '^#' "$ASSEMBLIES" | tail -n +2 | while IFS=$'\t' read -r db clade size lastmod nchrom phrase sha; do
  [ -n "$db" ] || continue
  dest="$DOWNLOAD_DIR/$db"
  mkdir -p "$dest"
  url="$BASE/$db/database/rmsk.txt.gz"
  echo "[$(date -Is)] $db: $url (pinned $size bytes, Last-Modified $lastmod)"

  # identity check: upstream must still be the pinned object
  hdr="$(curl -fsSIL --retry 5 --retry-delay 5 --max-time 60 "$url" | tr -d '\r')"
  up_size="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  up_mod="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  if [ "$up_size" != "$size" ] || [ "$up_mod" != "$lastmod" ]; then
    echo "FATAL: $db upstream changed: Content-Length '$up_size' Last-Modified '$up_mod' (pinned '$size' '$lastmod')" >&2
    exit 1
  fi

  out="$dest/rmsk.txt.gz"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "$db: already present"
  else
    curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 -o "$out.part" "$url"
    got="$(stat -c %s "$out.part")"
    [ "$got" = "$size" ] || { echo "FATAL: $db got $got bytes, pinned $size" >&2; exit 1; }
    mv -f "$out.part" "$out"
  fi
  gzip -t "$out" || { echo "FATAL: $db rmsk.txt.gz fails gzip integrity test" >&2; exit 1; }

  small_get "$BASE/$db/database/rmsk.sql" "$dest/rmsk.sql"
  small_get "$BASE/$db/bigZips/README.txt" "$dest/bigZips_README.txt"
done

# schema, first rows, rights phrases, sha256 (fatal if pinned and different)
python3 -I "$RECIPE_DIR/scripts/rmsk.py" check-download --assemblies "$ASSEMBLIES" \
  --download-dir "$DOWNLOAD_DIR" --out "$DOWNLOAD_DIR/validation.json"

du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
