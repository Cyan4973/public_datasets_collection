#!/usr/bin/env bash
# Fetch, for each of the 97 pinned EMPIAR-13527 A1_off (Laser-OFF) Falcon 4i EER
# movies, only (1) the file tail holding the acquisition XML and the complete
# BigTIFF IFD chain (about 376 KB) and (2) the two selected EER frames
# (TIFF pages floor(n/3) and floor(2n/3)): each as one byte range covering the
# page's per-frame XML (tag 65002) and its compressed strip (about 0.5 MB).
# The movies themselves (850 MB-1 GB each, 89.5 GB in total) are never fetched
# whole. Expected transfer: about 132 MB.
#
# Every range is fetched with curl --range, must have exactly the expected byte
# length (and the tail's Content-Range must report the pinned file size), and is
# semantically validated before it is moved into place: the IFD chain must have
# numberOfFrames pages, all compression 65001 at 4096x4096 with one strip, the
# acquisition XML must hash to its pin, and every selected frame must decode to
# exactly 2^24 sensor positions with < 128 zero padding bits and an event count
# equal to its per-frame dose metadata.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="empiar_13527_falcon4i_eer_electron_event_index_u32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/eer_events.py"
UA="openzl-public-datasets-acquisition/1.0"
ENTRY_URL="https://www.ebi.ac.uk/empiar/api/entry/13527/"
FAQ_URL="https://www.ebi.ac.uk/empiar/faq"
BASE_URL="https://ftp.ebi.ac.uk/empiar/world_availability/13527/data/A1_off/eer"

mkdir -p "$DOWNLOAD_DIR/tails" "$DOWNLOAD_DIR/frames" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 "$PY" selftest
N_MOVIES="$(python3 "$PY" count)"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

fetch_small() {
  local url="$1" target="$2" attempt
  for attempt in 1 2 3 4 5; do
    if curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$target.part" "$url"; then
      mv "$target.part" "$target"
      return 0
    fi
    echo "fetch of $url failed (attempt $attempt); pausing"
    sleep $((attempt * 15))
  done
  echo "ERROR: could not fetch $url" >&2
  exit 1
}

# fetch_range URL FIRST LAST TARGET [FILE_SIZE [ETAG]]: fetch bytes FIRST..LAST into
# TARGET.part; the result must be exactly LAST-FIRST+1 bytes, and when FILE_SIZE
# is given the response Content-Range must report it as the complete length
# (and a returned ETag must equal the pinned one).
fetch_range() {
  local url="$1" first="$2" last="$3" part="$4.part" fsize="${5:-}" fetag="${6:-}" want attempt rc total got_etag
  want=$((last - first + 1))
  for attempt in 1 2 3 4 5 6 7 8; do
    rm -f "$part" "$part.hdr"
    rc=0
    curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$want" --range "$first-$last" \
      --dump-header "$part.hdr" --user-agent "$UA" --output "$part" "$url" || rc=$?
    if (( rc == 0 )) && [[ "$(file_size "$part")" == "$want" ]]; then
      if [[ -n "$fsize" ]]; then
        total="$(tr -d '\r' < "$part.hdr" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); v=a[2]} END{print v}')"
        if [[ "$total" != "$fsize" ]]; then
          echo "ERROR: $url reports total size '$total', pinned $fsize" >&2
          exit 1
        fi
        got_etag="$(tr -d '\r' < "$part.hdr" | awk 'tolower($1)=="etag:"{v=$2} END{gsub(/"/,"",v); print v}')"
        if [[ -n "$fetag" && -n "$got_etag" && "$got_etag" != "$fetag" ]]; then
          echo "ERROR: $url ETag '$got_etag' differs from pinned '$fetag' (file replaced?)" >&2
          exit 1
        fi
      fi
      rm -f "$part.hdr"
      return 0
    fi
    echo "range $first-$last of $(basename "$url"): curl rc=$rc size=$(file_size "$part")/$want (attempt $attempt); pausing"
    sleep $((attempt * 10))
  done
  echo "ERROR: could not fetch bytes $first-$last of $url" >&2
  exit 1
}

fetch_small "$ENTRY_URL" "$DOWNLOAD_DIR/empiar_13527_entry.json"
python3 "$PY" check-entry "$DOWNLOAD_DIR/empiar_13527_entry.json"
fetch_small "$FAQ_URL" "$DOWNLOAD_DIR/empiar_faq.html"
python3 "$PY" check-license "$DOWNLOAD_DIR/empiar_faq.html"
fetch_small "$BASE_URL/" "$DOWNLOAD_DIR/eer_listing.html"
python3 "$PY" check-listing "$DOWNLOAD_DIR/eer_listing.html"

count=0
frames=0
while IFS=$'\t' read -r name size etag tstart; do
  count=$((count + 1))
  url="$BASE_URL/$name"
  tail="$DOWNLOAD_DIR/tails/${name%.eer}.tail"
  if [[ -f "$tail" ]] && python3 "$PY" check-tail "$tail" "$name" >/dev/null 2>&1; then
    echo "cache_hit tail $name ($count/$N_MOVIES)"
  else
    rm -f "$tail"
    echo "fetch tail $name bytes $tstart-$((size - 1)) ($count/$N_MOVIES)"
    fetch_range "$url" "$tstart" "$((size - 1))" "$tail" "$size" "$etag"
    if ! python3 "$PY" check-tail "$tail.part" "$name" >/dev/null; then
      echo "ERROR: tail of $name failed validation; partial removed" >&2
      rm -f "$tail.part"
      exit 1
    fi
    mv "$tail.part" "$tail"
  fi
  while read -r page first last; do
    frame="$DOWNLOAD_DIR/frames/${name%.eer}_p$(printf '%04d' "$page").bin"
    if [[ -f "$frame" ]] && python3 "$PY" check-frame "$frame" "$name" "$page" "$tail" >/dev/null 2>&1; then
      echo "cache_hit frame $name page=$page"
    else
      rm -f "$frame"
      fetch_range "$url" "$first" "$last" "$frame"
      if ! python3 "$PY" check-frame "$frame.part" "$name" "$page" "$tail"; then
        echo "ERROR: frame $page of $name failed validation; partial removed" >&2
        rm -f "$frame.part"
        exit 1
      fi
      mv "$frame.part" "$frame"
    fi
    frames=$((frames + 1))
  done < <(python3 "$PY" check-tail "$tail" "$name")
done < <(python3 "$PY" pins)

if (( count != N_MOVIES || frames != 2 * N_MOVIES )); then
  echo "ERROR: processed $count movies and $frames frames, expected $N_MOVIES and $((2 * N_MOVIES))" >&2
  exit 1
fi
python3 "$PY" inventory --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID movies=$count frames=$frames"
