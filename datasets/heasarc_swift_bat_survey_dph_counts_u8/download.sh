#!/usr/bin/env bash
# Download the 30 pinned Swift BAT pointed survey detector-plane-histogram
# files sw<obsid>bsvpbo*.dph.gz listed in sources.tsv (one per month bucket,
# 2005_01..2025_12, resolved by discover.sh) from the official HEASARC Swift
# archive, plus the NASA SMD data-license page as rights evidence.  Every
# file must match its pinned gzip size and gzip magic; after the transfer
# loop scripts/check_payload.py validates each payload semantically (gzip
# CRC, BAT_DPH found by EXTNAME, Survey_80 / LDPEBINS 80 / TDIM (80,286,173)
# / pinned 11-column layout / NAXIS1, pinned NAXIS2, CHECKSUM, DATASUM and
# data offset, DATASUM recomputed, every DPH_COUNTS value in 0..255 or the
# TNULL sentinel).  Invalid files are deleted and the run fails, so a re-run
# refetches them.  Total: 30 files, 42,022,819 bytes.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_swift_bat_survey_dph_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
DPH_DIR="$DOWNLOAD_DIR/dph"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
EXPECTED_FILES=30
EXPECTED_BYTES=42022819
EVIDENCE_URL="https://science.data.nasa.gov/about/license"
UA="openzl-public-datasets-swift-bat/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DPH_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Rights evidence: NASA SMD data license (CC0 for NASA-led missions).
evidence="$DOWNLOAD_DIR/evidence/nasa_smd_data_license.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$evidence.part" "$EVIDENCE_URL"
mv "$evidence.part" "$evidence"
python3 -I -B "$CHECK" evidence "$evidence"

# Liveness: one-byte range GET on the first pinned file.
first_url="$(awk -F'\t' 'NR==2 {print $4}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --retry 5 --retry-delay 5 --retry-all-errors \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

count=0
bytes=0
fetched=0
# sources.tsv columns: 1 month, 2 obsid, 3 file_name, 4 url, 5 size_bytes
while IFS='|' read -r month obsid filename url size_bytes; do
  if [[ ! "$filename" =~ ^sw${obsid}bsvpbo[0-9a-f]+g[0-9a-f]+\.dph\.gz$ ]] || \
     [[ "$url" != "https://heasarc.gsfc.nasa.gov/FTP/swift/data/obs/${month}/${obsid}/bat/survey/${filename}" ]]; then
    echo "FATAL unexpected file name or URL $filename / $url" >&2
    exit 1
  fi
  target="$DPH_DIR/$filename"
  if [[ -e "$target" && "$(stat -c %s "$target")" != "$size_bytes" ]]; then
    echo "stale cached file=$filename; refetching"
    rm -f "$target"
  fi
  if [[ ! -e "$target" ]]; then
    if [[ -e "$target.part" ]] && (( $(stat -c %s "$target.part") >= size_bytes )); then
      rm -f "$target.part"
    fi
    ok=0
    for attempt in 1 2 3 4 5; do
      if curl --fail --silent --show-error --location -C - \
          --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
          --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
          --user-agent "$UA" --output "$target.part" "$url"; then
        ok=1
        break
      fi
      echo "retry file=$filename attempt=$attempt"
      sleep $((attempt * 10))
    done
    if [[ "$ok" != 1 ]]; then
      echo "FATAL transfer failed file=$filename url=$url" >&2
      exit 1
    fi
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "FATAL size mismatch file=$filename expected=$size_bytes actual=$actual (upstream changed?)" >&2
      rm -f "$target.part"
      exit 1
    fi
    if [[ "$(head -c 2 "$target.part" | od -An -tx1 | tr -d ' \n')" != "1f8b" ]]; then
      echo "FATAL not a gzip payload file=$filename" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
    echo "[$(date -Is)] fetched $filename ($size_bytes bytes)"
  fi
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < <(awk -F'\t' 'NR > 1 {print $1 "|" $2 "|" $3 "|" $4 "|" $5}' "$SOURCES")

# Drop cached files from earlier selections that are no longer pinned.
for f in "$DPH_DIR"/*; do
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

echo "[$(date -Is)] transfers complete files=$count bytes=$bytes fetched_now=$fetched; validating"
python3 -I -B "$CHECK" all "$DPH_DIR" "$SOURCES" "$DOWNLOAD_DIR/download_plan.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
