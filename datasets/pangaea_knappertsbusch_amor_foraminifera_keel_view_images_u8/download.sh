#!/usr/bin/env bash
# Download the PANGAEA.855899 data table and the 35 pinned AMOR keel-view TIFF slide archives
# (*_Tiff.zip, 6th table column; every 4th data row in table order: 34 slides of ODP Hole
# 154-925B and slide a of 154-926A; scripts/selection.tsv). Never fetches the *_Raw.zip or
# *.txt columns. Each archive must match its pinned byte size, whole-file SHA-256 and
# central-directory SHA-256 (which fixes every member's name, CRC-32 and sizes), pass zipfile CRC checks, contain only
# the expected AMOR members, and every TIFF member must be a 640x480 8-bit BlackIsZero
# uncompressed single-strip little-endian TIFF.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pangaea_knappertsbusch_amor_foraminifera_keel_view_images_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/amor.py"
SELECTION="$RECIPE_DIR/scripts/selection.tsv"
TABLE_URL="https://doi.pangaea.de/10.1594/PANGAEA.855899?format=textfile"
TABLE="$DOWNLOAD_DIR/PANGAEA.855899.tab"
EXPECTED_FILES=35
EXPECTED_BYTES=104680465

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

# 1. PANGAEA data table (~52 kB): license line, row list and the selection are re-derived from it.
table_ok() { [[ -s "$TABLE" ]] && python3 -I "$TOOL" table --table "$TABLE" --selection "$SELECTION"; }
if ! table_ok 2>/dev/null; then
  for attempt in $(seq 1 20); do
    code="$(curl -sS -L --max-time 120 -o "$TABLE.part" -w '%{http_code}' "$TABLE_URL" || true)"
    if [[ "$code" == "200" ]]; then
      mv "$TABLE.part" "$TABLE"
      break
    fi
    echo "table attempt $attempt: HTTP $code; retrying in 15s"
    rm -f "$TABLE.part"
    sleep 15
  done
fi
table_ok || { echo "PANGAEA table missing or invalid (license/selection re-derivation failed)" >&2; exit 1; }

# 2. Slide archives.
mapfile -t JOBS < <(python3 -I "$TOOL" list --selection "$SELECTION")
[[ "${#JOBS[@]}" -eq "$EXPECTED_FILES" ]] || { echo "expected $EXPECTED_FILES selected archives, got ${#JOBS[@]}" >&2; exit 1; }

for job in "${JOBS[@]}"; do
  IFS=$'\t' read -r name url size <<<"$job"
  final="$DOWNLOAD_DIR/$name"
  part="$final.part"
  if [[ -f "$final" ]] && python3 -I "$TOOL" check-zip --file "$final" --selection "$SELECTION" >/dev/null 2>&1; then
    echo "cache_hit $name"
    continue
  fi
  rm -f "$final"
  have=0
  [[ -f "$part" ]] && have="$(stat -c %s "$part")"
  if (( have > size )); then
    echo "discarding oversize partial $name ($have > $size)"; rm -f "$part"; have=0
  fi
  if (( have < size )); then
    echo "[$(date -Is)] fetch $name resume_from=$have size=$size"
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 -o "$part" "$url"
  fi
  have="$(stat -c %s "$part")"
  if (( have != size )); then
    echo "size mismatch for $name: $have != pinned $size" >&2
    (( have > size )) && rm -f "$part"
    exit 1
  fi
  if ! python3 -I "$TOOL" check-zip --file "$part" --name "$name" --selection "$SELECTION"; then
    mv "$part" "$final.invalid"
    echo "invalid payload for $name (kept as $final.invalid)" >&2
    exit 1
  fi
  mv "$part" "$final"
done

# 3. Inventory: re-validate everything and record observed SHA-256 for build/verify.
total_bytes=0
: > "$DOWNLOAD_DIR/SHA256SUMS.tmp"
for job in "${JOBS[@]}"; do
  IFS=$'\t' read -r name url size <<<"$job"
  python3 -I "$TOOL" check-zip --file "$DOWNLOAD_DIR/$name" --selection "$SELECTION"
  (cd "$DOWNLOAD_DIR" && sha256sum "$name") >> "$DOWNLOAD_DIR/SHA256SUMS.tmp"
  total_bytes=$((total_bytes + $(stat -c %s "$DOWNLOAD_DIR/$name")))
done
[[ "$total_bytes" -eq "$EXPECTED_BYTES" ]] || { echo "total bytes $total_bytes != $EXPECTED_BYTES" >&2; exit 1; }
mv "$DOWNLOAD_DIR/SHA256SUMS.tmp" "$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=${#JOBS[@]} bytes=$total_bytes"
