#!/usr/bin/env bash
# Fetch the 393 pinned ROSAT PSPC-B pointed-observation basic event files
# (<seq>_bas.fits.Z, Unix compress) listed in sources.tsv, plus the HEASARC
# data-use page (rights evidence). Every file is decompressed and checked
# (FITS CHECKSUM of every HDU, header selection rules, STDEVT schema, pinned
# NAXIS2 / CHECKSUM / DATASUM / DATE-OBS, PHA within 1..256) before it is kept.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_rosat_pspcb_event_pha_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
BAS_DIR="$DOWNLOAD_DIR/bas"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
EXPECTED_FILES=393
EXPECTED_BYTES=531239778
EVIDENCE_URL="https://heasarc.gsfc.nasa.gov/docs/heasarc/data_policy.html"
UA="openzl-public-datasets-rosat-pspc/1.0"

mkdir -p "$BAS_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

command -v gzip >/dev/null || { echo "FATAL gzip CLI required to validate .Z payloads" >&2; exit 1; }

# Rights evidence: HEASARC "Use of HEASARC Data" page.
evidence="$DOWNLOAD_DIR/evidence/heasarc_data_policy.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$evidence.part" "$EVIDENCE_URL"
mv "$evidence.part" "$evidence"
python3 -I "$CHECK" evidence "$evidence"

# Liveness: one-byte range GET on the first pinned file.
first_url="$(awk -F'\t' 'NR==2 {print $4}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'filename\tsize_bytes\tnevents\tsha256\n' > "$plan.part"
count=0
bytes=0
fetched=0
# sources.tsv columns: 3 filename, 4 url, 5 size_bytes, 6 nevents,
# 7 stdevt_checksum, 8 stdevt_datasum, 9 date_obs
while IFS='|' read -r filename url size_bytes nevents cks dsum date_obs; do
  target="$BAS_DIR/$filename"
  sha=""
  if [[ -s "$target" ]]; then
    if [[ "$(stat -c %s "$target")" != "$size_bytes" ]] \
      || ! sha="$(python3 -I "$CHECK" bas "$target" "$filename" "$size_bytes" "$nevents" "$cks" "$dsum" "$date_obs")"; then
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
      --speed-limit 1024 --speed-time 120 --max-filesize 60000000 \
      --user-agent "$UA" --output "$target.part" "$url"
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "FATAL size mismatch file=$filename expected=$size_bytes actual=$actual" >&2
      rm -f "$target.part"
      exit 1
    fi
    if [[ "$(head -c 2 "$target.part" | od -An -tx1 | tr -d ' \n')" != "1f9d" ]]; then
      echo "FATAL not a Unix-compress (1f9d) payload file=$filename" >&2
      rm -f "$target.part"
      exit 1
    fi
    if ! sha="$(python3 -I "$CHECK" bas "$target.part" "$filename" "$size_bytes" "$nevents" "$cks" "$dsum" "$date_obs")"; then
      echo "FATAL semantic validation failed file=$filename" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
    echo "fetched file=$filename bytes=$size_bytes nevents=$nevents sha256=$sha"
  fi
  printf '%s\t%s\t%s\t%s\n' "$filename" "$size_bytes" "$nevents" "$sha" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < <(awk -F'\t' 'NR > 1 {print $3 "|" $4 "|" $5 "|" $6 "|" $7 "|" $8 "|" $9}' "$SOURCES")
mv "$plan.part" "$plan"

# Drop cached files from earlier selections that are no longer pinned.
for f in "$BAS_DIR"/*_bas.fits.Z "$BAS_DIR"/*_bas.fits.Z.part; do
  [[ -e "$f" ]] || continue
  base="$(basename "$f" .part)"
  if ! awk -F'\t' -v n="$base" 'NR > 1 && $3 == n {found=1} END {exit !found}' "$SOURCES"; then
    echo "pruning unpinned cached file $(basename "$f")"
    rm -f "$f"
  fi
done

if [[ "$count" != "$EXPECTED_FILES" || "$bytes" != "$EXPECTED_BYTES" ]]; then
  echo "FATAL unexpected selection totals files=$count bytes=$bytes (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
