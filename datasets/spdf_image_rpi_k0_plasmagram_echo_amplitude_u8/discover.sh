#!/usr/bin/env bash
# Documents how sources.tsv was resolved (not called by download.sh).
# Lists the anonymous NASA HDRL S3 mirror of SPDF/CDAWeb for im_k0_rpi day
# files 2000-2005, applies the target-date selection rule in
# scripts/discover.py, fetches the first 64 KiB of each selected file to pin
# its Amplitude record count, and diffs the result against sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="spdf_image_rpi_k0_plasmagram_echo_amplitude_u8"
WORK="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com"

mkdir -p "$WORK/hdr" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start"

rm -f "$WORK"/list_*.xml
for year in 2000 2001 2002 2003 2004 2005; do
  # Each year holds < 1000 keys, so one ListObjectsV2 page suffices.
  curl --globoff -fsS --retry 5 --retry-delay 2 --max-time 120 \
    -o "$WORK/list_$year.xml" "$BUCKET/?list-type=2&max-keys=1000&prefix=spdf/cdaweb/data/image/rpi/rpi_k0/$year/"
  if grep -q '<IsTruncated>true' "$WORK/list_$year.xml"; then
    echo "listing for $year truncated" >&2; exit 1
  fi
done

python3 -I -B "$RECIPE_DIR/scripts/discover.py" select --work "$WORK" > "$WORK/selected.tsv"
while IFS=$'\t' read -r ymd key size etag lm; do
  mkdir -p "$WORK/hdr/$ymd"
  [[ -s "$WORK/hdr/$ymd/0-65536.bin" ]] || \
    curl --globoff -fsS --retry 5 --max-time 120 -r 0-65535 \
      -o "$WORK/hdr/$ymd/0-65536.bin" "$BUCKET/$key"
done < "$WORK/selected.tsv"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" pin --work "$WORK" > "$WORK/sources.tsv"

if cmp -s "$WORK/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "discovery identical to pinned sources.tsv"
else
  echo "discovery differs from pinned sources.tsv:"
  diff "$RECIPE_DIR/sources.tsv" "$WORK/sources.tsv" | head -20 || true
fi
echo "[$(date -Is)] discover done days=$(($(wc -l < "$WORK/sources.tsv") - 1))"
