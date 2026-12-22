#!/usr/bin/env bash
# Fetch the pinned MSL CheMin ETR raw CCD frames listed in sources.tsv: each
# frame is one 698,716-byte row of a CHEMIN_ETR .dat product, fetched with an
# HTTP byte range (offset row x 698,716) so only the selected frames are
# transferred, plus each product's detached PDS3 label (whole file).
# Every file is validated: labels by pinned size + volume-manifest MD5 +
# label keywords; frames by exact size, pinned SHA-256 of the 312-byte frame
# header + housekeeping, pinned SCI_FRAME_CHECKSUM word, header words
# (698712, 0x4FA00001, 698700) and 12-bit value range. The host answers bad
# names with an HTTP 200 HTML page, so transport success is never trusted.
# Re-runs keep validated files and re-fetch the rest (each frame < 1 MB).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_msl_chemin_etr_raw_ccd_frame_u16"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-6}"
EXPECTED_SOURCES_SHA256="f842a77a3b40bcd32721c4e0b3af9f2804029d7c4ea76470ec1ca34991183964"

mkdir -p "$DOWNLOAD_DIR/frames" "$DOWNLOAD_DIR/labels" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# Validate the source plan before any network I/O; emit the fetch list
# (local name, URL, byte range, expected size).
FETCH_LIST="$LOG_DIR/fetch_list.tsv"
python3 -I "$RECIPE_DIR/scripts/etr.py" fetchlist --sources "$SOURCES" > "$FETCH_LIST"

# file_ok <path> <size> <kind> <hash>: size plus pinned hash (label: MD5 of the
# whole file; frame: SHA-256 of its first 312 bytes = header + housekeeping).
file_ok() {
  [[ -f "$1" && "$(stat -c %s "$1")" == "$2" ]] || return 1
  case "$3" in
    md5) [[ "$(md5sum "$1" | cut -d' ' -f1)" == "$4" ]] ;;
    head312) [[ "$(head -c 312 "$1" | sha256sum | cut -d' ' -f1)" == "$4" ]] ;;
    *) return 1 ;;
  esac
}

fetch_one() {
  local name="$1" url="$2" range="$3" size="$4" kind="$5" hash="$6"
  local target="$DOWNLOAD_DIR/$name" attempt
  if file_ok "$target" "$size" "$kind" "$hash"; then
    return 0
  fi
  rm -f "$target"
  for attempt in 1 2 3 4 5; do
    rm -f "$target.part"
    curl -fL -sS --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --max-filesize 2000000 -r "$range" -o "$target.part" "$url" || true
    if file_ok "$target.part" "$size" "$kind" "$hash"; then
      mv "$target.part" "$target"
      return 0
    fi
    if [[ -f "$target.part" ]] && head -c 64 "$target.part" | grep -qi '<html\|<!doctype'; then
      echo "html_error_page attempt=$attempt $name" >&2
    else
      echo "size_or_hash_mismatch attempt=$attempt $name got_bytes=$(stat -c %s "$target.part" 2>/dev/null || echo none) want=$size" >&2
    fi
    sleep $((attempt * 5))
  done
  rm -f "$target.part"
  echo "FAILED $name" >&2
  return 1
}
export -f fetch_one file_ok
export DOWNLOAD_DIR

xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _ < "$FETCH_LIST"

# Semantic validation of every label and frame (hashes, layout, header, range).
python3 -I "$RECIPE_DIR/scripts/etr.py" check --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"
echo "download_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
