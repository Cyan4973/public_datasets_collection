#!/usr/bin/env bash
# Fetch the 50 pinned Cassini RSS X-band 1 km ring occultation profiles
# (CORSS_8001 *_TAU_01KM.TAB, one DSN station per occultation event) listed in
# sources.tsv, plus the selection evidence (volume index, MD5 list, all 100
# X-band TAU_01KM labels) and the volume AAREADME, from the PDS Rings Node.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pds_rings_corss_xband_ring_occultation_profile_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TAB_DIR="$DOWNLOAD_DIR/tab"
LABEL_DIR="$DOWNLOAD_DIR/labels"
EVID_DIR="$DOWNLOAD_DIR/evidence"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
VOLUME="https://pds-rings.seti.org/holdings/volumes/CORSS_8xxx/CORSS_8001"
MD5_URL="https://pds-rings.seti.org/holdings/checksums-volumes/CORSS_8xxx/CORSS_8001_md5.txt"
UA="openzl-public-datasets-corss/1.0"
EXPECTED_EVENTS=50
EXPECTED_TAB_BYTES=2299422240

mkdir -p "$TAB_DIR" "$LABEL_DIR" "$EVID_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

md5_of() { md5sum "$1" | cut -d' ' -f1; }

# fetch_small <url> <target> <size|-> <md5>: small file pinned by MD5 (and size when given).
fetch_small() {
  local url="$1" target="$2" size="$3" md5="$4"
  if [[ -s "$target" && "$(md5_of "$target")" == "$md5" ]]; then
    return 0
  fi
  rm -f "$target.part"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
    --user-agent "$UA" --output "$target.part" "$url"
  if [[ "$size" != "-" && "$(stat -c %s "$target.part")" != "$size" ]]; then
    echo "FATAL size mismatch for $url (expected $size, got $(stat -c %s "$target.part"))" >&2
    rm -f "$target.part"; exit 1
  fi
  if [[ "$(md5_of "$target.part")" != "$md5" ]]; then
    echo "FATAL MD5 mismatch for $url (expected $md5)" >&2
    rm -f "$target.part"; exit 1
  fi
  mv "$target.part" "$target"
}

# Liveness: one-byte range GET on the first pinned table.
first_url="$(awk -F'\t' 'NR==2 {print $10}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

# Checksum list (pinned as resolved 2026-11-30), then evidence pinned by it.
fetch_small "$MD5_URL" "$EVID_DIR/CORSS_8001_md5.txt" 325301 90979846f0c00f16c53e40a82666c210
MD5_LIST="$EVID_DIR/CORSS_8001_md5.txt"
md5_for() { awk -v p="CORSS_8001/$1" '$2 == p {print $1}' "$MD5_LIST"; }
fetch_small "$VOLUME/aareadme.txt" "$EVID_DIR/aareadme.txt" 10669 "$(md5_for aareadme.txt)"
python3 -I "$CHECK" evidence "$EVID_DIR/aareadme.txt"
fetch_small "$VOLUME/index/index.lbl" "$EVID_DIR/index.lbl" 16253 "$(md5_for index/index.lbl)"
fetch_small "$VOLUME/index/index.tab" "$EVID_DIR/index.tab" 506046 "$(md5_for index/index.tab)"
python3 -I "$CHECK" index "$EVID_DIR/index.tab" "$EVID_DIR/index.lbl"

# All 100 X-band TAU_01KM labels (selection evidence), each pinned by the MD5 list.
nlabels=0
while read -r rel; do
  target="$LABEL_DIR/$(basename "$rel")"
  want="$(md5_for "$rel")"
  [[ -n "$want" ]] || { echo "FATAL $rel missing from MD5 list" >&2; exit 1; }
  fetch_small "$VOLUME/$rel" "$target" - "$want"
  python3 -I "$CHECK" label "$target" "$MD5_LIST" "$rel"
  nlabels=$((nlabels + 1))
done < <(python3 -I "$CHECK" list-labels "$EVID_DIR/index.tab")
echo "labels_ok count=$nlabels"

# Re-derive the selection from the fresh index + labels; must equal sources.tsv.
python3 -I "$CHECK" select "$EVID_DIR/index.tab" "$MD5_LIST" "$LABEL_DIR" "$SOURCES"

count=0
tab_bytes=0
fetched=0
while IFS='|' read -r product tab_url tab_size tab_md5 lbl_url; do
  name="$(basename "$tab_url")"
  tab="$TAB_DIR/$name"
  lbl="$LABEL_DIR/$(basename "$lbl_url")"
  if [[ -s "$tab" ]]; then
    if [[ "$(stat -c %s "$tab")" != "$tab_size" || "$(md5_of "$tab")" != "$tab_md5" ]]; then
      echo "stale_or_invalid_cache product=$product; refetching"
      rm -f "$tab"
    fi
  fi
  if [[ ! -s "$tab" ]]; then
    if [[ -s "$tab.part" ]] && (( $(stat -c %s "$tab.part") > tab_size )); then
      rm -f "$tab.part"
    fi
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize 100000000 \
      --user-agent "$UA" --output "$tab.part" "$tab_url"
    actual="$(stat -c %s "$tab.part")"
    if [[ "$actual" != "$tab_size" ]]; then
      echo "FATAL size mismatch product=$product expected=$tab_size actual=$actual" >&2
      rm -f "$tab.part"; exit 1
    fi
    got="$(md5_of "$tab.part")"
    if [[ "$got" != "$tab_md5" ]]; then
      echo "FATAL MD5 mismatch product=$product expected=$tab_md5 actual=$got" >&2
      rm -f "$tab.part"; exit 1
    fi
    if ! python3 -I "$CHECK" tab "$tab.part" "$lbl"; then
      echo "FATAL semantic validation failed product=$product" >&2
      rm -f "$tab.part"; exit 1
    fi
    mv "$tab.part" "$tab"
    fetched=$((fetched + 1))
    echo "fetched product=$product bytes=$tab_size md5=$tab_md5"
  fi
  count=$((count + 1))
  tab_bytes=$((tab_bytes + tab_size))
done < <(awk -F'\t' 'NR > 1 {print $1 "|" $10 "|" $11 "|" $12 "|" $13}' "$SOURCES")

if [[ "$count" != "$EXPECTED_EVENTS" || "$tab_bytes" != "$EXPECTED_TAB_BYTES" ]]; then
  echo "FATAL unexpected selection totals events=$count tab_bytes=$tab_bytes (expected $EXPECTED_EVENTS / $EXPECTED_TAB_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID events=$count tab_bytes=$tab_bytes fetched_now=$fetched labels=$nlabels"
