#!/usr/bin/env bash
# Fetch the 31 SELENE LRS SS-high v2.0 products pinned in sources.tsv (one
# detached .lbl + one .img each; 447,096,000 .img bytes + 83,795 .lbl bytes)
# from the anonymous ISAS/JAXA DARTS PDS3 archive.
#
# The DARTS server answers "accept-ranges: none" and ignores HTTP Range, so
# partial transfers cannot be resumed: each file is fetched whole into a .part
# file (stall-bounded, no --max-time), validated, then renamed. Re-runs skip
# files that were already accepted; leftover .part files are discarded.
#
# Semantic validation (scripts/lrs_ss.py):
#   .lbl  exact pinned size + sha256; PDS3 label parses; LINE_SAMPLES = RECORD_BYTES
#         = REPETITIONS = 12000, 41-byte HEADER entries, ^IMAGE record 42,
#         FILE_RECORDS = 41 + LINES, 8-bit LSB unsigned, SDR-W, Pmin/Pmax windows,
#         and agreement with the pinned geometry in sources.tsv
#   .img  exact pinned size == FILE_RECORDS*RECORD_BYTES; server ETag == pinned
#         ETag; every non-blank 41-byte header entry starts with an ISO time inside
#         the label START/STOP window (+-5 s); image object not constant.
# Finally every file is re-validated and SHA256SUMS is written.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darts_selene_lrs_sndr_ss_high_radargram_echo_dn_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://data.darts.isas.jaxa.jp/pub/pds3/sln-l-lrs-5-sndr-ss-high-v2.0"
UA="openzl-public-datasets-selene-lrs-download/1.0"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_PRODUCTS=31
EXPECTED_IMG_BYTES=447096000
EXPECTED_LBL_BYTES=83795
MAX_TRIES=6

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

n="$(awk -F'\t' 'NR>1' "$SOURCES" | wc -l)"
[[ "$n" = "$EXPECTED_PRODUCTS" ]] || { echo "sources.tsv has $n rows, expected $EXPECTED_PRODUCTS" >&2; exit 1; }
b="$(awk -F'\t' 'NR>1{s+=$5} END{printf "%d", s}' "$SOURCES")"
[[ "$b" = "$EXPECTED_IMG_BYTES" ]] || { echo "sources.tsv img bytes $b != $EXPECTED_IMG_BYTES" >&2; exit 1; }
b="$(awk -F'\t' 'NR>1{s+=$3} END{printf "%d", s}' "$SOURCES")"
[[ "$b" = "$EXPECTED_LBL_BYTES" ]] || { echo "sources.tsv lbl bytes $b != $EXPECTED_LBL_BYTES" >&2; exit 1; }

PY=(python3 -I -B "$RECIPE_DIR/scripts/lrs_ss.py" --repo-root "$REPO_ROOT"
    --data-dir "$DATA_DIR" --sources "$SOURCES")

# Liveness: HEAD the first pinned label (a range GET would return the whole file).
first="$(awk -F'\t' 'NR==2{print $1"/data/"$2".lbl"}' "$SOURCES")"
curl -fsS -I --max-time 60 --retry 3 --user-agent "$UA" -o /dev/null "$BASE/$first"

rm -f "$DOWNLOAD_DIR"/*.part "$DOWNLOAD_DIR"/*.hdr

fetch() {  # fetch <day> <product> <ext>
  local day="$1" pid="$2" ext="$3"
  local dst="$DOWNLOAD_DIR/$pid.$ext" part="$DOWNLOAD_DIR/$pid.$ext.part" hdr="$DOWNLOAD_DIR/$pid.$ext.hdr"
  local try=0
  while (( try < MAX_TRIES )); do
    try=$((try + 1))
    rm -f "$part" "$hdr"
    if curl --fail --silent --show-error --location \
         --retry 5 --retry-delay 5 --retry-all-errors \
         --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
         --user-agent "$UA" -D "$hdr" -o "$part" "$BASE/$day/data/$pid.$ext"; then
      if [[ "$ext" = lbl ]]; then
        if "${PY[@]}" check-lbl "$pid" "$part"; then mv -f "$part" "$dst"; rm -f "$hdr"; return 0; fi
      else
        if "${PY[@]}" check-img "$pid" "$part" "$hdr"; then mv -f "$part" "$dst"; rm -f "$hdr"; return 0; fi
      fi
    fi
    echo "[$(date -Is)] $pid.$ext attempt $try failed; retrying" >&2
    sleep $((10 * try))
  done
  rm -f "$part" "$hdr"
  echo "giving up on $pid.$ext after $MAX_TRIES attempts" >&2
  return 1
}

i=0
while IFS=$'\t' read -r day pid; do
  i=$((i + 1))
  for ext in lbl img; do
    if [[ -s "$DOWNLOAD_DIR/$pid.$ext" ]]; then continue; fi
    fetch "$day" "$pid" "$ext"
  done
  echo "[$(date -Is)] $i/$EXPECTED_PRODUCTS $pid ok"
  sleep 1
done < <("${PY[@]}" list)

"${PY[@]}" validate

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
