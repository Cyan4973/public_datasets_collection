#!/usr/bin/env bash
# Fetch the 119 pinned NuSTAR nu<obsid>_mast.fits.gz files listed in sources.tsv
# (resolved by discover.py) from the HEASARC archive, plus the license evidence
# pages. Every file is gunzipped in memory and checked (FITS CHECKSUM/DATASUM
# of every HDU, MAST_ASPECT schema, pinned size / NAXIS2 / DATASUM, 0.25 s row
# cadence, fixed T_FBOB_z and zero Q_FBOB_x/y) before it is kept.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_nustar_mast_aspect_metrology_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MAST_DIR="$DOWNLOAD_DIR/mast"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
EXPECTED_FILES=119
EXPECTED_BYTES=99240131
LICENSE_URL="https://science.data.nasa.gov/about/license"
POLICY_URL="https://heasarc.gsfc.nasa.gov/docs/heasarc/data_policy.html"
UA="openzl-public-datasets-nustar-mast/1.0"

mkdir -p "$MAST_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Rights evidence: NASA SMD data license page and HEASARC data policy.
for pair in "nasa_smd_license.html|$LICENSE_URL" "heasarc_data_policy.html|$POLICY_URL"; do
  name="${pair%%|*}"
  url="${pair#*|}"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
    --output "$DOWNLOAD_DIR/evidence/$name.part" "$url"
  mv "$DOWNLOAD_DIR/evidence/$name.part" "$DOWNLOAD_DIR/evidence/$name"
done
python3 -I "$CHECK" evidence "$DOWNLOAD_DIR/evidence/nasa_smd_license.html" "$DOWNLOAD_DIR/evidence/heasarc_data_policy.html"

# Liveness: one-byte range GET on the first pinned file.
first_url="$(awk -F'\t' 'NR==2 {print $4}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'obsid\tfilename\tsize_bytes\tnaxis2\tsha256\n' > "$plan.part"
count=0
bytes=0
fetched=0
# sources.tsv columns: 1 obsid, 4 url, 5 size_bytes, 6 naxis2, 7 datasum
while IFS='|' read -r obsid url size_bytes naxis2 datasum; do
  filename="nu${obsid}_mast.fits.gz"
  target="$MAST_DIR/$filename"
  sha=""
  if [[ -s "$target" ]]; then
    if ! sha="$(python3 -I "$CHECK" mast "$target" "$obsid" "$size_bytes" "$naxis2" "$datasum")"; then
      echo "stale_or_invalid_cache file=$filename; refetching"
      rm -f "$target"
      sha=""
    fi
  fi
  if [[ ! -s "$target" ]]; then
    if [[ -s "$target.part" ]] && (( $(stat -c %s "$target.part") > size_bytes )); then
      rm -f "$target.part"
    fi
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
      --user-agent "$UA" --output "$target.part" "$url"
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "FATAL size mismatch file=$filename expected=$size_bytes actual=$actual" >&2
      rm -f "$target.part"
      exit 1
    fi
    if ! sha="$(python3 -I "$CHECK" mast "$target.part" "$obsid" "$size_bytes" "$naxis2" "$datasum")"; then
      echo "FATAL semantic validation failed file=$filename" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
    echo "fetched file=$filename bytes=$size_bytes rows=$naxis2 sha256=$sha"
  fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$obsid" "$filename" "$size_bytes" "$naxis2" "$sha" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < <(awk -F'\t' 'NR > 1 {print $1 "|" $4 "|" $5 "|" $6 "|" $7}' "$SOURCES")
mv "$plan.part" "$plan"

# Drop cached files from earlier selections that are no longer pinned.
for f in "$MAST_DIR"/*_mast.fits.gz "$MAST_DIR"/*_mast.fits.gz.part; do
  [[ -e "$f" ]] || continue
  base="$(basename "$f" .part)"
  if ! awk -F'\t' -v n="$base" 'NR > 1 && ("nu" $1 "_mast.fits.gz") == n {found=1} END {exit !found}' "$SOURCES"; then
    echo "pruning unpinned cached file $(basename "$f")"
    rm -f "$f"
  fi
done

if [[ "$count" != "$EXPECTED_FILES" || "$bytes" != "$EXPECTED_BYTES" ]]; then
  echo "FATAL unexpected selection totals files=$count bytes=$bytes (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
