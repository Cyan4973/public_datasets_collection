#!/usr/bin/env bash
# Metadata-only discovery that produced scripts/empad_ranges.tsv.
#
# Fetches the session1/241028_ptycho autoindex, keeps the 18 scans named
# NN_320kx_S11G5_2700mm_300x300_uf1000nm_3.69mrad (the two 450kx S11G6 scans
# are excluded), and for each scan fetches its directory listing, its
# acquisition XML (whose name varies per scan) and a HEAD of
# scan_x300_y300.raw (must be 5,990,400,000 bytes = 90,000 x 66,560). For each
# selected raster row (y1 = 20 + 7k and y1 + 150 for the k-th scan in name
# order) it range-fetches the first and the last 66,560-byte frame, validates
# both (metadata trailer = 90000/300/300/frame_index, finite non-integral
# detector values, bright-field disk present), and emits one pin row with the
# XML SHA-256 and the first-frame SHA-256. Total transfer is about 5 MB.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="empiar_13137_empad_ptychography_diffraction_f32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
OUT_DIR="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/empad_frames.py"
BASE_URL="https://ftp.ebi.ac.uk/empiar/world_availability/13137/data/session1/241028_ptycho"
UA="openzl-public-datasets-empiar-discovery/1.0"
CURL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors --max-time 300 --user-agent "$UA")

mkdir -p "$OUT_DIR/probe" "$OUT_DIR/xml" "$OUT_DIR/listings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discovery start dataset=$DATASET_ID"

read -r FRAME_BYTES RAW_SIZE RANGE_BYTES FRAMES < <(python3 -I "$PY" constants)

# The EBI autoindex intermittently answers 200 with an empty table; retry
# until the listing contains NEEDLE.
fetch_listing() {
  local url="$1" target="$2" needle="$3" attempt
  for attempt in 1 2 3 4 5 6 7 8; do
    "${CURL[@]}" --max-filesize 2000000 --output "$target" "$url"
    grep -q -- "$needle" "$target" && return 0
    echo "listing $url lacks $needle (attempt $attempt); retrying"
    sleep $((attempt * 5))
  done
  echo "ERROR: listing $url never contained $needle" >&2
  exit 1
}

fetch_listing "$BASE_URL/" "$OUT_DIR/listing_241028_ptycho.html" '74_320kx_S11G5'

PINS="$OUT_DIR/empad_ranges.tsv"
printf 'slot\tscan_dir\txml_name\txml_sha256\traster_y\tstart_byte\tlength_bytes\tfirst_frame_sha256\n' > "$PINS.part"
declare -A XMLNAME
while IFS=$'\t' read -r slot scan y start len; do
  if [[ -z "${XMLNAME[$scan]:-}" ]]; then
    fetch_listing "$BASE_URL/$scan/" "$OUT_DIR/listings/$scan.html" 'href="scan_x300_y300.raw"'
    mapfile -t xmls < <(grep -o 'href="[^"/]*\.xml"' "$OUT_DIR/listings/$scan.html" | sed 's/^href="//; s/"$//')
    if (( ${#xmls[@]} != 1 )); then
      echo "ERROR: $scan lists ${#xmls[@]} XML files: ${xmls[*]}" >&2
      exit 1
    fi
    XMLNAME[$scan]="${xmls[0]}"
    "${CURL[@]}" --max-filesize 100000 --output "$OUT_DIR/xml/$scan.xml" "$BASE_URL/$scan/${xmls[0]}"
    size="$("${CURL[@]}" --head "$BASE_URL/$scan/scan_x300_y300.raw" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
    if [[ "$size" != "$RAW_SIZE" ]]; then
      echo "ERROR: $scan raw size $size != $RAW_SIZE" >&2
      exit 1
    fi
  fi
  last_start=$((start + len - FRAME_BYTES))
  "${CURL[@]}" --range "$start-$((start + FRAME_BYTES - 1))" --max-filesize "$FRAME_BYTES" \
    --output "$OUT_DIR/probe/${scan:0:2}_y$y.first" "$BASE_URL/$scan/scan_x300_y300.raw"
  "${CURL[@]}" --range "$last_start-$((last_start + FRAME_BYTES - 1))" --max-filesize "$FRAME_BYTES" \
    --output "$OUT_DIR/probe/${scan:0:2}_y$y.last" "$BASE_URL/$scan/scan_x300_y300.raw"
  python3 -I - "$PY" "$OUT_DIR/probe/${scan:0:2}_y$y.last" "$y" "$FRAMES" <<'EOF'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("ef", sys.argv[1]); ef = importlib.util.module_from_spec(spec); spec.loader.exec_module(ef)
y, n = int(sys.argv[3]), int(sys.argv[4])
ef.frame_stats(open(sys.argv[2], "rb").read(), y * 300 + n - 1, sys.argv[2])
EOF
  python3 -I "$PY" probe-row --slot "$slot" --scan-dir "$scan" --xml-name "${XMLNAME[$scan]}" \
    --xml "$OUT_DIR/xml/$scan.xml" --frame "$OUT_DIR/probe/${scan:0:2}_y$y.first" --y "$y" >> "$PINS.part"
done < <(python3 -I "$PY" selected "$OUT_DIR/listing_241028_ptycho.html")
mv "$PINS.part" "$PINS"
echo "pins written to $PINS ($(($(wc -l < "$PINS") - 1)) ranges); copy to $RECIPE_DIR/scripts/empad_ranges.tsv"
echo "[$(date -Is)] discovery done dataset=$DATASET_ID"
