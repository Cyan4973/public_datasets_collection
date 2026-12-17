#!/usr/bin/env bash
# Metadata-only discovery that produced scripts/eer_movies.tsv.
#
# Fetches the EMPIAR-13527 data/A1_off/eer/ autoindex (97 Laser-OFF .eer
# movies) and, for every movie, three small byte ranges: the 16-byte BigTIFF
# header (its Content-Range gives the exact file size, the response ETag is
# pinned), the first 512 bytes of the IFD region (page-0 IFD: compression must
# be 65001, and it locates the acquisition XML, private tag 65001), and the
# acquisition XML itself (camera, serial number, frame count, dose). The recipe
# parser emits one pin row per movie. Total transfer is about 150 KB.
# Run with DATA_DIR pointing at scratch if you do not want .data/discovery/.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="empiar_13527_falcon4i_eer_electron_event_index_u32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
OUT_DIR="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/eer_events.py"
BASE_URL="https://ftp.ebi.ac.uk/empiar/world_availability/13527/data/A1_off/eer"
UA="openzl-public-datasets-empiar-discovery/1.0"
CURL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors --max-time 120 --user-agent "$UA")

mkdir -p "$OUT_DIR/probe" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discovery start dataset=$DATASET_ID"

"${CURL[@]}" --max-filesize 5000000 --output "$OUT_DIR/eer_listing.html" "$BASE_URL/"

PINS="$OUT_DIR/eer_movies.tsv"
printf 'file_name\tsize_bytes\tetag\tfirst_ifd_offset\tacq_xml_offset\tacq_xml_bytes\tacq_xml_sha256\tn_frames\ttotal_dose\tmean_dose_rate\texposure_time_s\ttimestamp\n' > "$PINS.part"
while read -r name; do
  p="$OUT_DIR/probe/${name%.eer}"
  "${CURL[@]}" --range 0-15 --dump-header "$p.hdr.txt" --output "$p.hdr" "$BASE_URL/$name"
  size="$(tr -d '\r' < "$p.hdr.txt" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); v=a[2]} END{print v}')"
  etag="$(tr -d '\r' < "$p.hdr.txt" | awk 'tolower($1)=="etag:"{v=$2} END{gsub(/"/,"",v); print v}')"
  [[ "$size" =~ ^[0-9]+$ ]] || { echo "no Content-Range size for $name" >&2; exit 1; }
  first="$(python3 "$PY" probe-row --name "$name" --size "$size" --header "$p.hdr" --first-ifd)"
  "${CURL[@]}" --range "$first-$((first + 511))" --output "$p.ifd0" "$BASE_URL/$name"
  read -r xo xl < <(python3 "$PY" probe-row --name "$name" --size "$size" --header "$p.hdr" --ifd0 "$p.ifd0")
  "${CURL[@]}" --range "$xo-$((xo + xl - 1))" --output "$p.xml" "$BASE_URL/$name"
  python3 "$PY" probe-row --name "$name" --size "$size" --etag "$etag" --header "$p.hdr" \
    --ifd0 "$p.ifd0" --xml "$p.xml" | tee -a "$PINS.part"
done < <(python3 "$PY" listing-names "$OUT_DIR/eer_listing.html")
mv "$PINS.part" "$PINS"
echo "pins written to $PINS ($(($(wc -l < "$PINS") - 1)) movies); copy to $RECIPE_DIR/scripts/eer_movies.tsv"
echo "[$(date -Is)] discovery done dataset=$DATASET_ID"
