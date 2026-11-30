#!/usr/bin/env bash
# Fetch the first 4 MiB of each of 64 pinned hourly Simrad EK80 .raw files
# (Saildrone SD1045 and SD1046, NOAA SWFSC 2019 California Current survey)
# from the public anonymous NOAA NCEI Water-Column Sonar Data Archive bucket
# s3://noaa-wcsd-pds, plus the two per-drone READMEs and the S3 listings.
# Every range GET carries If-Match with the pinned S3 ETag, so S3 answers
# 412 instead of serving bytes from a changed object. Every prefix must pass
# EK80 datagram framing and yield accepted 38 kHz pings before it is kept.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="noaa_wcsd_saildrone_ek80_wbt_complex_samples_f32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/ek80_raw.py"
BUCKET="https://noaa-wcsd-pds.s3.amazonaws.com"
PREFIX_BYTES=4194304

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$TOOL" selftest

small_get() {  # url output
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 300 \
    --output "$2" "$1"
}

# 1. Current S3 listings: every pinned object must still exist with the pinned
#    size and ETag before any payload is fetched.
for DRONE in SD1045 SD1046; do
  LISTING="$DOWNLOAD_DIR/listing_${DRONE}.xml"
  small_get "$BUCKET/?list-type=2&prefix=data/raw/Reuben_Lasker/${DRONE}-2019-06/&max-keys=1000" "$LISTING.part"
  python3 -I "$TOOL" listing "$LISTING.part" "$DRONE"
  mv "$LISTING.part" "$LISTING"
done

# 2. Per-drone READMEs (DOI provenance), pinned by size and MD5 (= S3 ETag).
while read -r DRONE SIZE MD5 DOI; do
  README="$DOWNLOAD_DIR/README_${DRONE}-2019-06_EK80.md"
  small_get "$BUCKET/data/raw/Reuben_Lasker/${DRONE}-2019-06/README_${DRONE}-2019-06_EK80.md" "$README.part"
  [[ "$(stat -c %s "$README.part")" == "$SIZE" ]] || { echo "$DRONE README size changed" >&2; exit 1; }
  [[ "$(md5sum "$README.part" | awk '{print $1}')" == "$MD5" ]] || { echo "$DRONE README MD5 changed" >&2; exit 1; }
  grep -q "$DOI" "$README.part" || { echo "$DRONE README lacks DOI $DOI" >&2; exit 1; }
  mv "$README.part" "$README"
done <<'EOF'
SD1045 2218 9c77950b1b72e11c13efe251366f4176 10.25921/yx41-d114
SD1046 2218 760043f8250b1e3e98de8a5a4ade51eb 10.25921/bs2z-2040
EOF

# 3. Pinned 4 MiB prefixes. Small enough that a failed transfer is simply
#    restarted; each is validated before the rename.
total=0
n=0
SUMS="$DOWNLOAD_DIR/prefix_sha256.tsv"
: > "$SUMS.part"
while read -r DRONE NAME SIZE ETAG LOCAL; do
  target="$DOWNLOAD_DIR/$LOCAL"
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$PREFIX_BYTES" ]] && python3 -I "$TOOL" check "$target" >/dev/null </dev/null; then
    echo "validated existing $LOCAL"
  else
    rm -f "$target" "$target.part"
    echo "[$(date -Is)] fetching first $PREFIX_BYTES bytes of $DRONE/$NAME (object $SIZE bytes, ETag $ETAG)"
    curl --fail --location --silent --show-error --retry 10 --retry-delay 5 \
      --speed-limit 1024 --speed-time 120 \
      --range "0-$((PREFIX_BYTES - 1))" --header "If-Match: \"$ETAG\"" \
      --output "$target.part" "$BUCKET/data/raw/Reuben_Lasker/${DRONE}-2019-06/EK80/$NAME" </dev/null
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$PREFIX_BYTES" ]]; then
      echo "prefix size mismatch for $NAME: $actual != $PREFIX_BYTES" >&2
      rm -f "$target.part"
      exit 1
    fi
    if ! python3 -I "$TOOL" check "$target.part" </dev/null; then
      echo "EK80 validation failed for $NAME" >&2
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  printf '%s\t%s\n' "$(sha256sum "$target" | awk '{print $1}')" "$LOCAL" >> "$SUMS.part"
  total=$((total + PREFIX_BYTES))
  n=$((n + 1))
done < <(python3 -I "$TOOL" files)
mv "$SUMS.part" "$SUMS"

echo "prefixes: $n files, $total bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
