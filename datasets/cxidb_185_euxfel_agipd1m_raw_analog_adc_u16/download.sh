#!/usr/bin/env bash
# CXIDB ID 185 (European XFEL SPB/SFX lysozyme, AGIPD-1M raw): fetch only pinned
# byte ranges of 144 raw module files (one per run x module), never whole files.
#
# Per file (about 23.4 GB upstream) scripts/pins.tsv lists:
#   * 'meta' ranges: the HDF5 header region and the B-tree nodes / small
#     cellId, trainId, pulseId chunks on the path to one 32-frame data chunk
#     (exact offset, length, SHA-256; about 0.1-0.2 MB per file);
#   * 'frame' ranges: the analog plane (plane 0, 131,072 bytes) of 8 frames of
#     that chunk. The digital gain plane that follows each analog plane is not
#     fetched.
# Every range must come back as HTTP 206 with exactly the pinned length, under
# --max-filesize (Cloudflare sometimes answers a Range GET with a full 200 body;
# a 23 GB body is refused before it starts). Meta ranges must match their
# SHA-256; frame ranges must pass the analog-plane checks (14-bit range, >=256
# distinct values, no dominant value, plausible pedestal mean). A semantically
# invalid payload is fatal. Validated ranges are kept, so re-runs resume.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="cxidb_185_euxfel_agipd1m_raw_analog_adc_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/agipd185.py"
UA="openzl-public-datasets-acquisition/1.0"
PAGE_URL="https://cxidb.org/id-185.html"
RUNS="r0079 r0080 r0084 r0085 r0095 r0096 r0097 r0098 r0099"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

small_get() {  # small_get URL OUT MAXBYTES
  curl --fail --silent --show-error --location --retry 8 --retry-delay 10 --retry-all-errors \
    --connect-timeout 60 --max-time 300 --max-filesize "$3" --user-agent "$UA" \
    --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Landing page: CC0 sentence + JSON-LD licence + raw/ link.
small_get "$PAGE_URL" "$DOWNLOAD_DIR/id-185.html" 2000000
python3 -I "$PY" check-license "$DOWNLOAD_DIR/id-185.html"

# 2. Run listings: every pinned file must still be published.
mkdir -p "$DOWNLOAD_DIR/listings"
for run in $RUNS; do
  small_get "https://cxidb.org/data/185/raw/$run/" "$DOWNLOAD_DIR/listings/$run.html" 5000000
  python3 -I "$PY" check-listing "$run" "$DOWNLOAD_DIR/listings/$run.html"
done

# 3. Pinned byte ranges, one curl process (connection reuse) per source file.
if python3 -I "$PY" check-all "$DOWNLOAD_DIR" >/dev/null 2>&1; then
  echo "cache_hit: all pinned ranges already present and valid"
else
  mapfile -t FILES < <(python3 -I "$PY" files)
  n=${#FILES[@]}
  i=0
  for name in "${FILES[@]}"; do
    i=$((i + 1))
    ok=0
    for attempt in $(seq 1 12); do
      cfg="$DOWNLOAD_DIR/.curl_${name%.h5}.cfg"
      wlog="$DOWNLOAD_DIR/.curl_${name%.h5}.writeout"
      python3 -I "$PY" curl-config "$DOWNLOAD_DIR" "$name" > "$cfg"
      rm -f "$wlog"
      if [[ -s "$cfg" ]]; then
        # every transfer's options (range, max-filesize, retries, stall limits) live in its config group
        curl --silent --show-error --config "$cfg" > "$wlog" || echo "curl exited $? for $name (attempt $attempt)"
      fi
      rc=0
      python3 -I "$PY" accept "$DOWNLOAD_DIR" "$name" "$wlog" || rc=$?
      rm -f "$cfg" "$wlog"
      if (( rc == 0 )); then ok=1; break; fi
      if (( rc != 4 )); then
        echo "ERROR: $name returned a semantically invalid payload (rc=$rc)" >&2
        exit 1
      fi
      sleep $(( attempt < 6 ? attempt * 10 : 60 ))
    done
    if (( ok != 1 )); then
      echo "ERROR: could not fetch all pinned ranges of $name" >&2
      exit 1
    fi
    echo "ok $name ($i/$n)"
  done
  python3 -I "$PY" check-all "$DOWNLOAD_DIR"
fi

(cd "$DOWNLOAD_DIR" && find . -name '*.bin' -printf '%P\n' | sort | xargs sha256sum > SHA256SUMS.realized)
echo "range files: $(wc -l < "$DOWNLOAD_DIR/SHA256SUMS.realized"), bytes: $(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
