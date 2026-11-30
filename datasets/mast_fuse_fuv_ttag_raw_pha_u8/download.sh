#!/usr/bin/env bash
# Fetch the 445 pinned FUSE segment-1A raw time-tag photon files
# (<obs><exp>1attagfraw.fit.gz) listed in sources.tsv, plus the MAST data-use
# policy page (rights evidence).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mast_fuse_fuv_ttag_raw_pha_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TTAG_DIR="$DOWNLOAD_DIR/ttag"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
EXPECTED_FILES=445
EXPECTED_BYTES=583184876
EVIDENCE_URL="https://archive.stsci.edu/publishing/data-use"
UA="openzl-public-datasets-fuse-ttag/1.0"

mkdir -p "$TTAG_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Rights evidence: MAST data-use policy (public domain / CC0 default; FUSE not
# among the not-public-domain collections).
evidence="$DOWNLOAD_DIR/evidence/mast_data_use.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$evidence.part" "$EVIDENCE_URL"
mv "$evidence.part" "$evidence"
python3 "$CHECK" evidence "$evidence"

# Liveness: one-byte range GET on the first pinned file.
first_url="$(awk -F'\t' 'NR==2 {print $3}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'filename\tsize_bytes\tgzip_crc32\tnevents\tsha256\n' > "$plan.part"
count=0
bytes=0
fetched=0
# sources.tsv columns: 2 filename, 3 url, 4 size_bytes, 5 gzip_crc32, 6 gzip_isize, 7 nevents
while IFS='|' read -r filename url size_bytes crc32 isize nevents; do
  target="$TTAG_DIR/$filename"
  sha=""
  if [[ -s "$target" ]]; then
    if [[ "$(stat -c %s "$target")" != "$size_bytes" ]] \
      || ! sha="$(python3 "$CHECK" ttag "$target" "$filename" "$crc32" "$isize" "$nevents")"; then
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
      --speed-limit 1024 --speed-time 120 --max-filesize 50000000 \
      --user-agent "$UA" --output "$target.part" "$url"
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "FATAL size mismatch file=$filename expected=$size_bytes actual=$actual" >&2
      rm -f "$target.part"
      exit 1
    fi
    if ! sha="$(python3 "$CHECK" ttag "$target.part" "$filename" "$crc32" "$isize" "$nevents")"; then
      echo "FATAL semantic validation failed file=$filename" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
    echo "fetched file=$filename bytes=$size_bytes nevents=$nevents sha256=$sha"
  fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$filename" "$size_bytes" "$crc32" "$nevents" "$sha" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < <(awk -F'\t' 'NR > 1 {print $2 "|" $3 "|" $4 "|" $5 "|" $6 "|" $7}' "$SOURCES")
mv "$plan.part" "$plan"

# Drop cached files from earlier selections that are no longer pinned.
for f in "$TTAG_DIR"/*attagfraw.fit.gz "$TTAG_DIR"/*attagfraw.fit.gz.part; do
  [[ -e "$f" ]] || continue
  base="$(basename "$f" .part)"
  if ! awk -F'\t' -v n="$base" 'NR > 1 && $2 == n {found=1} END {exit !found}' "$SOURCES"; then
    echo "pruning unpinned cached file $(basename "$f")"
    rm -f "$f"
  fi
done

if [[ "$count" != "$EXPECTED_FILES" || "$bytes" != "$EXPECTED_BYTES" ]]; then
  echo "FATAL unexpected selection totals files=$count bytes=$bytes (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
