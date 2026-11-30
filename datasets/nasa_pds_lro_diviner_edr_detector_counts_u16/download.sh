#!/usr/bin/env bash
# Download the 24 pinned LRO Diviner EDR hourly tables (sources.tsv), their
# PDS3 labels and DLRE_EDR.FMT from the NASA PDS Geosciences Node.
# Resumable (curl -C -, stall-based limits), size + MD5 pinned per file, and
# every table is fully parsed (check-tab) before it is accepted.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lro_diviner_edr_detector_counts_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/diviner_edr.py"
BASE="https://pds-geosciences.wustl.edu/lro/lro-l-dlre-2-edr-v1/lrodlr_0001"
FMT_BYTES=100088
FMT_SHA256="26319ee97871f63b4b14e2a4499f58e45ce8130809be9b96745e2fe7bcd9d5a7"
EXPECTED_PRODUCTS=24
UA="openzl-public-datasets-diviner-edr/1.0"
CURL_SMALL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --max-time 300 --user-agent "$UA")
CURL_BIG=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" self-test < /dev/null

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }
file_md5() { md5sum "$1" | cut -d' ' -f1; }

# Liveness and range support: one-byte range GET on the first pinned table.
read -r first_product first_dir first_bytes < <(awk -F'\t' 'NR == 2 { print $1, $2, $3 }' "$SOURCES")
live_headers="$DOWNLOAD_DIR/liveness.headers"
"${CURL_SMALL[@]}" --max-time 120 --range 0-0 --dump-header "$live_headers" --output /dev/null \
  "$BASE/data/$first_dir/${first_product}_edr.tab" < /dev/null
if ! grep -qiE "^content-range: bytes 0-0/${first_bytes}[[:space:]]*$" "$live_headers"; then
  echo "FATAL: ${first_product}_edr.tab size changed or byte ranges unsupported" >&2
  cat "$live_headers" >&2
  exit 1
fi
rm -f "$live_headers"
echo "liveness=ok first=${first_product}_edr.tab bytes=$first_bytes"

# 1. Table structure file.
fmt="$DOWNLOAD_DIR/dlre_edr.fmt"
if [ "$(file_size "$fmt")" != "$FMT_BYTES" ] || [ "$(sha256sum "$fmt" | cut -d' ' -f1)" != "$FMT_SHA256" ]; then
  rm -f "$fmt.part"
  "${CURL_SMALL[@]}" --output "$fmt.part" "$BASE/label/dlre_edr.fmt" < /dev/null
  if [ "$(file_size "$fmt.part")" != "$FMT_BYTES" ] || [ "$(sha256sum "$fmt.part" | cut -d' ' -f1)" != "$FMT_SHA256" ]; then
    echo "FATAL: dlre_edr.fmt changed upstream (size/SHA-256 differ from the pin)" >&2
    exit 1
  fi
  mv "$fmt.part" "$fmt"
fi
python3 -I "$TOOL" check-fmt --fmt "$fmt" < /dev/null

# 2. Labels and hourly tables.
total=$(($(wc -l < "$SOURCES") - 1))
n=0
while IFS=$'\t' read -r product rel_dir tab_bytes tab_md5 rows lbl_md5 _rest; do
  [ "$product" = "product" ] && continue
  n=$((n + 1))
  case "$product" in 2012[01][0-9][0-3][0-9][0-2][0-9]) ;; *) echo "FATAL: unexpected product id $product" >&2; exit 1 ;; esac
  case "$rel_dir" in "2012/${product:0:6}/${product:0:8}") ;; *) echo "FATAL: unexpected directory $rel_dir" >&2; exit 1 ;; esac
  dir="$DOWNLOAD_DIR/$rel_dir"
  mkdir -p "$dir"

  label="$dir/${product}_edr.lbl"
  if [ ! -f "$label" ] || [ "$(file_md5 "$label")" != "$lbl_md5" ]; then
    rm -f "$label.part"
    "${CURL_SMALL[@]}" --output "$label.part" "$BASE/data/$rel_dir/${product}_edr.lbl" < /dev/null
    if [ "$(file_md5 "$label.part")" != "$lbl_md5" ]; then
      echo "FATAL: ${product}_edr.lbl MD5 differs from the pin" >&2
      exit 1
    fi
    mv "$label.part" "$label"
  fi
  python3 -I "$TOOL" check-label --sources "$SOURCES" --product "$product" --label "$label" < /dev/null

  tab="$dir/${product}_edr.tab"
  if [ "$(file_size "$tab")" = "$tab_bytes" ] && [ "$(file_md5 "$tab")" = "$tab_md5" ]; then
    echo "have $n/$total $product bytes=$tab_bytes"
    continue
  fi
  rm -f "$tab"
  part="$tab.part"
  if [ "$(file_size "$part")" -gt "$tab_bytes" ]; then
    rm -f "$part"
  fi
  for attempt in 1 2 3 4 5 6 7 8; do
    [ "$(file_size "$part")" = "$tab_bytes" ] && break
    if "${CURL_BIG[@]}" --continue-at - --output "$part" "$BASE/data/$rel_dir/${product}_edr.tab" < /dev/null; then
      break
    fi
    echo "retry product=$product attempt=$attempt have=$(file_size "$part")/$tab_bytes" >&2
    if [ "$(file_size "$part")" -gt "$tab_bytes" ]; then
      rm -f "$part"
    fi
    sleep $((attempt * 15))
  done
  if [ "$(file_size "$part")" != "$tab_bytes" ]; then
    echo "FATAL: ${product}_edr.tab is $(file_size "$part") bytes, expected $tab_bytes" >&2
    exit 1
  fi
  if ! python3 -I "$TOOL" check-tab --sources "$SOURCES" --product "$product" --fmt "$fmt" --label "$label" --tab "$part" < /dev/null; then
    echo "FATAL: ${product}_edr.tab failed size/MD5/semantic validation; removing the file" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$tab"
  echo "fetched $n/$total $product bytes=$tab_bytes rows=$rows"
done < "$SOURCES"

if [ "$n" != "$EXPECTED_PRODUCTS" ]; then
  echo "FATAL: expected $EXPECTED_PRODUCTS pinned products, processed $n" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$n"
