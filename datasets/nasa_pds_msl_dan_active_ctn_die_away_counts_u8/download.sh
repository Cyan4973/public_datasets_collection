#!/usr/bin/env bash
# Download the 1,706 pinned MSL DAN active-mode EDR products (PRODUCT_ID type
# code EAC; .dat + PDS3 .lbl, listed in sources.tsv with sizes and MD5s from
# the volume list msldan_0xxx_261207.md5) and DAN_EDR_ACTIV.FMT from the NASA
# PDS Geosciences Node. Small files (13 KB-398 KB), fetched with limited
# concurrency (4); resumable (.part + curl -C -), stall-based limits, every
# file MD5-checked, every label checked semantically at the end.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_msl_dan_active_ctn_die_away_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/dan_edr.py"
BASE="https://pds-geosciences.wustl.edu/msl/msl-m-dan-2-edr-v1/msldan_0xxx"
FMT_BYTES=12248
FMT_SHA256="37c33e9fc0a7146f8cd320e5d30a5cf603f42682981cd46d2afc0ed187de4e9f"
EXPECTED_PRODUCTS=1706
EXPECTED_DAT_BYTES=413725712
UA="openzl-public-datasets-msl-dan-edr/1.0"
JOBS=4
export DOWNLOAD_DIR BASE UA

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" self-test < /dev/null

n=$(($(wc -l < "$SOURCES") - 1))
sum=$(awk -F'\t' 'NR > 1 { s += $4 } END { printf "%d", s }' "$SOURCES")
if [ "$n" != "$EXPECTED_PRODUCTS" ] || [ "$sum" != "$EXPECTED_DAT_BYTES" ]; then
  echo "FATAL: sources.tsv lists $n products / $sum bytes, expected $EXPECTED_PRODUCTS / $EXPECTED_DAT_BYTES" >&2
  exit 1
fi

# Liveness and range support: one-byte range GET on the first pinned product.
read -r first_dir first_prod first_bytes < <(awk -F'\t' 'NR == 2 { print $2, $3, $4 }' "$SOURCES")
hdr="$DOWNLOAD_DIR/liveness.headers"
curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors --max-time 120 \
  --user-agent "$UA" --range 0-0 --dump-header "$hdr" --output /dev/null "$BASE/$first_dir/$first_prod.dat" < /dev/null
if ! tr -d '\r' < "$hdr" | grep -qiE "^content-range: bytes 0-0/${first_bytes}$"; then
  echo "FATAL: $first_prod.dat size changed or byte ranges unsupported" >&2
  cat "$hdr" >&2
  exit 1
fi
rm -f "$hdr"
echo "liveness=ok first=$first_prod.dat bytes=$first_bytes"

# 1. Table structure file (SHA-256 pinned; its MD5 63914fe9... matches the volume list).
fmt="$DOWNLOAD_DIR/dan_edr_activ.fmt"
if [ "$(stat -c %s "$fmt" 2>/dev/null || echo 0)" != "$FMT_BYTES" ] || [ "$(sha256sum "$fmt" | cut -d' ' -f1)" != "$FMT_SHA256" ]; then
  rm -f "$fmt.part"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 \
    --user-agent "$UA" --output "$fmt.part" "$BASE/label/dan_edr_activ.fmt" < /dev/null
  if [ "$(stat -c %s "$fmt.part")" != "$FMT_BYTES" ] || [ "$(sha256sum "$fmt.part" | cut -d' ' -f1)" != "$FMT_SHA256" ]; then
    echo "FATAL: dan_edr_activ.fmt changed upstream (size/SHA-256 differ from the pin)" >&2
    exit 1
  fi
  mv "$fmt.part" "$fmt"
fi
python3 -I "$TOOL" check-fmt --fmt "$fmt" < /dev/null

# 2. Products, limited concurrency. xargs exits non-zero if any fetch failed.
tail -n +2 "$SOURCES" | tr '\n' '\0' | xargs -0 -P "$JOBS" -n 1 bash "$RECIPE_DIR/scripts/fetch_product.sh"

# 3. Semantic checks: every label (PDS3, DAN_ACTIVE, PRODUCT_ID, 4240-byte rows,
#    FILE_RECORDS = ROWS, DAN_EDR_ACTIV.FMT) and every .dat size vs the pin.
#    Products whose size is not ROWS x 4240 are reported here and excluded by build.sh.
python3 -I "$TOOL" check-downloads --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR" < /dev/null

# 4. Remove stray partial files and products that are no longer pinned.
find "$DOWNLOAD_DIR/data" -type f -name '*.part' -delete
find "$DOWNLOAD_DIR/data" -type f \( -name '*.dat' -o -name '*.lbl' \) | while read -r f; do
  p="$(basename "${f%.*}")"
  if ! awk -F'\t' -v p="$p" 'NR > 1 && $3 == p { found = 1 } END { exit !found }' "$SOURCES"; then
    echo "prune unpinned ${f#"$DOWNLOAD_DIR"/}"
    rm -f -- "$f"
  fi
done
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$n"
