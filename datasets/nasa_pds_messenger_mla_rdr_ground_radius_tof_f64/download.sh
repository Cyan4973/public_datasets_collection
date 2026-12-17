#!/usr/bin/env bash
# Fetch the 326 pinned MESSENGER MLA orbital science RDR tables (see
# discover.sh / sources.tsv) from the NASA PDS Geosciences Node, volume
# MESSMLA_2101 (MESS-E/V/H-MLA-3/4-CDR/RDR-DATA-V2.0), plus their PDS3 labels
# and the shared column format label/mlascirdr.fmt.
#
#   1. label/mlascirdr.fmt (11,915 bytes, SHA-256 pinned; MD5 equals the
#      volume md5.tab entry), checked to declare RADIUS / CHANID /
#      TIME_OF_FLIGHT / STARTPLS_WIDTH at the byte positions the parser uses;
#   2. per table: <stem>.lbl (MD5 from index/md5.tab; FILE_RECORDS, ROWS,
#      ROW_BYTES, PRODUCT_ID, DATA_SET_ID, TARGET, phase, ^STRUCTURE checked)
#      and <stem>.tab (served size and volume MD5 pinned), fetched resumably
#      into a .part file, then validated semantically by scripts/mla_rdr.py
#      check-tab (exact header row, 230-byte CRLF rows, 24 columns, CHANID
#      codes 0-9 / A-Z (only 0-4 kept), every ground-return radius in 2380..2480 km and TOF in
#      1e3..2e7 ns) before the rename.
# Re-runs skip finished files and resume partial ones. Expected total
# 3,085,539,470 table bytes + ~0.9 MB of labels.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_messenger_mla_rdr_ground_radius_tof_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/mla_rdr.py"
BASE="https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-mla-3_4-cdr_rdr-data-v2/messmla_2101"
FMT_BYTES=11915
FMT_SHA256="9265b34daa40d4cc96fe2930b7e8a89c2061bafd4d55202decf8d6d2710a9ee9"
EXPECTED_TABLES=326
UA="openzl-public-datasets-mla-rdr/1.0"
CURL_SMALL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --max-time 300 --user-agent "$UA")
CURL_BIG=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" self-test

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }
file_md5() { md5sum "$1" | cut -d' ' -f1; }

# Liveness and byte-range support on the first pinned table.
read -r first_stem first_year first_month first_bytes < <(awk -F'\t' 'NR == 2 { print $1, $2, $3, $4 }' "$SOURCES")
live_headers="$DOWNLOAD_DIR/liveness.headers"
"${CURL_SMALL[@]}" --max-time 120 --range 0-0 --dump-header "$live_headers" --output /dev/null \
  "$BASE/rdr_radr/$first_year/$first_month/$first_stem.tab" < /dev/null
if ! grep -qiE "^content-range: bytes 0-0/${first_bytes}[[:space:]]*$" "$live_headers"; then
  echo "FATAL: $first_stem.tab size changed or byte ranges unsupported" >&2
  cat "$live_headers" >&2
  exit 1
fi
rm -f "$live_headers"
echo "liveness=ok first=$first_stem bytes=$first_bytes"

# 1. Column format.
fmt="$DOWNLOAD_DIR/mlascirdr.fmt"
if [ "$(file_size "$fmt")" != "$FMT_BYTES" ] || [ "$(sha256sum "$fmt" | cut -d' ' -f1)" != "$FMT_SHA256" ]; then
  rm -f "$fmt.part"
  "${CURL_SMALL[@]}" --output "$fmt.part" "$BASE/label/mlascirdr.fmt" < /dev/null
  if [ "$(file_size "$fmt.part")" != "$FMT_BYTES" ] || [ "$(sha256sum "$fmt.part" | cut -d' ' -f1)" != "$FMT_SHA256" ]; then
    echo "FATAL: mlascirdr.fmt changed upstream (size/SHA-256 differ from the pin)" >&2
    exit 1
  fi
  mv "$fmt.part" "$fmt"
fi
python3 -I "$TOOL" check-fmt --fmt "$fmt" < /dev/null

# 2. Labels and tables.
total=$(($(wc -l < "$SOURCES") - 1))
n=0
while IFS=$'\t' read -r stem year month tab_bytes tab_md5 rows lbl_md5 phase; do
  [ "$stem" = "stem" ] && continue
  n=$((n + 1))
  case "$stem" in mlascirdr1[1-5][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]) ;; *) echo "FATAL: bad stem $stem" >&2; exit 1 ;; esac
  dir="$DOWNLOAD_DIR/$year/$month"
  mkdir -p "$dir"
  url="$BASE/rdr_radr/$year/$month/$stem"

  label="$dir/$stem.lbl"
  if [ ! -f "$label" ] || [ "$(file_md5 "$label")" != "$lbl_md5" ]; then
    rm -f "$label.part"
    "${CURL_SMALL[@]}" --output "$label.part" "$url.lbl" < /dev/null
    mv "$label.part" "$label"
  fi
  python3 -I "$TOOL" check-label --sources "$SOURCES" --stem "$stem" --label "$label" < /dev/null

  tab="$dir/$stem.tab"
  if [ "$(file_size "$tab")" = "$tab_bytes" ] && [ "$(file_md5 "$tab")" = "$tab_md5" ]; then
    echo "have $n/$total $stem bytes=$tab_bytes"
    continue
  fi
  rm -f "$tab"
  part="$tab.part"
  if [ "$(file_size "$part")" -gt "$tab_bytes" ]; then
    rm -f "$part"
  fi
  for attempt in 1 2 3 4 5 6 7 8; do
    [ "$(file_size "$part")" = "$tab_bytes" ] && break
    if "${CURL_BIG[@]}" --continue-at - --output "$part" "$url.tab" < /dev/null; then
      break
    fi
    echo "retry $stem attempt=$attempt have=$(file_size "$part")/$tab_bytes" >&2
    if [ "$(file_size "$part")" -gt "$tab_bytes" ]; then
      rm -f "$part"
    fi
    sleep $((attempt * 15))
  done
  if [ "$(file_size "$part")" != "$tab_bytes" ]; then
    echo "FATAL: $stem.tab is $(file_size "$part") bytes, expected $tab_bytes" >&2
    exit 1
  fi
  if ! python3 -I "$TOOL" check-tab --sources "$SOURCES" --stem "$stem" --tab "$part" < /dev/null; then
    echo "FATAL: $stem.tab failed size/MD5/semantic validation; removing the partial file" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$tab"
  echo "fetched $n/$total $stem bytes=$tab_bytes rows=$rows phase=$phase"
done < "$SOURCES"

if [ "$n" != "$EXPECTED_TABLES" ]; then
  echo "FATAL: expected $EXPECTED_TABLES pinned tables, processed $n" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID tables=$n"
