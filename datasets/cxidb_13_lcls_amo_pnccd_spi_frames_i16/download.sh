#!/usr/bin/env bash
# Fetch the CXIDB ID 13 landing page (CC0 evidence + tar links) and, for each
# of the 23 amo15010 run tars r0068-r0131, only a bounded byte-range prefix
# that holds the first three per-shot CXI members (4.10-4.57 MB of a
# 7.6 MB-896 MB tar; 100,217,349 bytes in total). Length and SHA-256 of every
# prefix are pinned in scripts/sources.tsv.
#
# cxidb.org sits behind Cloudflare, which intermittently answers a Range GET
# with a full '200' body. Every chunk therefore carries --max-filesize and must
# be an exact '206 Content-Range: bytes S-E/<pinned tar size>'; anything else
# is discarded and retried. Partial prefixes are kept and resumed. Transfers
# are stall-bounded (--speed-limit/--speed-time), never --max-time bounded.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="cxidb_13_lcls_amo_pnccd_spi_frames_i16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/cxidb13.py"
UA="openzl-public-datasets-acquisition/1.0"
PAGE_URL="https://cxidb.org/id-13.html"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

# 1. Landing page: licence sentence, JSON-LD licence, every pinned tar linked.
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 \
  --max-time 300 --max-filesize 2000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/id-13.html.part" "$PAGE_URL"
mv "$DOWNLOAD_DIR/id-13.html.part" "$DOWNLOAD_DIR/id-13.html"
python3 -I "$PY" check-license "$DOWNLOAD_DIR/id-13.html"

# grow_to URL PART WANT TOTAL: extend PART with exact 206 ranges to WANT bytes.
grow_to() {
  local url="$1" part="$2" want="$3" total="$4"
  local chunk="$part.chunk" hdr="$part.hdr" attempt have rc got
  for attempt in $(seq 1 20); do
    have="$(file_size "$part")"
    if (( have > want )); then
      truncate -s "$want" "$part"
      have="$want"
    fi
    (( have == want )) && return 0
    rm -f "$chunk" "$hdr"
    rc=0
    curl --fail --silent --show-error --location --retry 3 --retry-delay 5 \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --max-filesize $((want - have + 1)) --user-agent "$UA" \
      --range "$have-$((want - 1))" --dump-header "$hdr" --output "$chunk" "$url" || rc=$?
    got="$(file_size "$chunk")"
    if (( got > 0 )); then
      if python3 -I "$PY" check-range-headers "$hdr" "$have" "$((want - 1))" "$total" && (( got <= want - have )); then
        cat "$chunk" >> "$part"
      else
        echo "discarding $got bytes without the exact 206 Content-Range"
      fi
    fi
    rm -f "$chunk" "$hdr"
    if (( rc != 0 )); then
      # rc=63: server sent a full 200 body (Range ignored); retry after a pause
      echo "curl exited $rc at $(file_size "$part")/$want bytes; pausing before retry $attempt"
      sleep $(( attempt < 6 ? attempt * 10 : 60 ))
    fi
  done
  echo "ERROR: could not grow $(basename "$part") to $want bytes" >&2
  return 1
}

# 2. Bounded prefixes of the run tars.
pins="$(python3 -I "$PY" pins)"
n_pins="$(printf '%s\n' "$pins" | wc -l)"
if (( n_pins != 23 )); then
  echo "ERROR: pin table yielded $n_pins tars, expected 23" >&2
  exit 1
fi
count=0
total_prefix=0
while IFS=$'\t' read -r tar url tar_size prefix_bytes prefix_sha; do
  count=$((count + 1))
  target="$DOWNLOAD_DIR/$tar.prefix"
  part="$target.part"
  if [[ -f "$target" ]]; then
    if python3 -I "$PY" check-prefix "$tar" "$target" >/dev/null 2>&1; then
      echo "cache_hit $tar ($count/$n_pins) $(file_size "$target") bytes"
      total_prefix=$((total_prefix + $(file_size "$target")))
      continue
    fi
    echo "discarding invalid local prefix of $tar"
    rm -f "$target"
  fi
  grow_to "$url" "$part" "$prefix_bytes" "$tar_size"
  rc=0
  python3 -I "$PY" check-prefix "$tar" "$part" || rc=$?
  if (( rc != 0 )); then
    echo "ERROR: $tar prefix failed tar/HDF5/frame validation (rc=$rc); partial removed" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  total_prefix=$((total_prefix + $(file_size "$target")))
  echo "ok $tar ($count/$n_pins) prefix=$(file_size "$target") bytes"
done <<< "$pins"

echo "prefix bytes total: $total_prefix"
(cd "$DOWNLOAD_DIR" && sha256sum ./*.prefix > SHA256SUMS.realized)
echo "[$(date -Is)] download done dataset=$DATASET_ID"
