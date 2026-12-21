#!/usr/bin/env bash
# Fetch the pinned MRO HiRISE RED5 channel-0 EDR files listed in sources.tsv (one per selected ESP
# orbit directory) plus the archive volume AAREADME.TXT (rights/citation evidence) from the
# University of Arizona HiRISE PDS node. Each EDR is pinned by exact size, by the SHA-256 of its
# 32,768-byte attached PDS3 label, and must pass the label/layout/gap semantic checks.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_mro_hirise_edr_red5_lut8_channel_dn_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RAW_DIR="$DOWNLOAD_DIR/raw"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
UA="openzl-public-datasets-hirise-edr/1.0"
EXPECTED_FILES=49
EXPECTED_BYTES=751784264

mkdir -p "$RAW_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# fetch_sized <url> <target> <size>: resumable fetch into <target>.part, validated by exact size.
fetch_sized() {
  local url="$1" target="$2" size="$3"
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    return 0
  fi
  rm -f "$target"
  if [[ -s "$target.part" ]] && (( $(stat -c %s "$target.part") > size )); then
    rm -f "$target.part"
  fi
  if [[ -s "$target.part" && "$(stat -c %s "$target.part")" == "$size" ]]; then
    mv "$target.part" "$target"
    return 0
  fi
  # The node answers bursts of 502s / stalls at times; resume (-C -) across up to 8 outer attempts.
  local attempt=1
  until curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((size + 1)) \
      --user-agent "$UA" --output "$target.part" "$url"; do
    if (( attempt >= 8 )); then
      echo "FATAL curl failed $attempt times for $url" >&2
      exit 1
    fi
    if [[ -s "$target.part" ]] && (( $(stat -c %s "$target.part") >= size )); then
      break
    fi
    echo "retry attempt=$attempt url=$url (sleep 60)" >&2
    attempt=$((attempt + 1))
    sleep 60
  done
  local actual
  actual="$(stat -c %s "$target.part")"
  if [[ "$actual" != "$size" ]]; then
    echo "FATAL size mismatch for $url (expected $size, got $actual bytes)" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
}

# Liveness: one-byte range GET on the first pinned EDR.
first_url="$(awk -F'\t' 'NR==2 {print $4}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

# Rights/citation evidence: archive volume AAREADME.TXT (PUBLICATION_DATE 2007-06-10), size + MD5 pinned.
readme="$DOWNLOAD_DIR/evidence/AAREADME.TXT"
fetch_sized "https://hirise-pds.lpl.arizona.edu/PDS/AAREADME.TXT" "$readme" 14861
if [[ "$(md5sum "$readme" | cut -d' ' -f1)" != "7c40143b8f9c5ea2391d6bb8ccb3ee00" ]]; then
  echo "FATAL AAREADME.TXT MD5 changed; re-check the rights/citation evidence" >&2
  rm -f "$readme"
  exit 1
fi
python3 "$CHECK" evidence "$readme"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'product_id\tsize_bytes\tlines\tsha256\tmissing_fraction\n' > "$plan.part"
count=0
bytes=0
fetched=0
while IFS='|' read -r product url size lines label_sha; do
  img="$RAW_DIR/$product.IMG"
  had=0
  [[ -s "$img" ]] && had=1
  fetch_sized "$url" "$img" "$size"
  if ! out="$(python3 "$CHECK" edr "$img" "$product" "$size" "$lines" "$label_sha")"; then
    echo "FATAL semantic validation failed product=$product" >&2
    rm -f "$img"
    exit 1
  fi
  if [[ "$had" == 0 ]]; then
    fetched=$((fetched + 1))
    echo "fetched product=$product bytes=$size sha256=${out%% *} missing_fraction=${out##* }"
  fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$product" "$size" "$lines" "${out%% *}" "${out##* }" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size))
done < <(awk -F'\t' 'NR > 1 {print $3 "|" $4 "|" $5 "|" $6 "|" $13}' "$SOURCES")
mv "$plan.part" "$plan"

if [[ "$count" != "$EXPECTED_FILES" || "$bytes" != "$EXPECTED_BYTES" ]]; then
  echo "FATAL unexpected totals files=$count bytes=$bytes (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
