#!/usr/bin/env bash
# Fetch the Portland I-205 freeway loop detector table (data.transportation.gov
# Socrata view 6bhp-rgk2, CC BY-SA 3.0) as one projected, ordered SODA CSV per
# dual-loop speed-trap detector (52 detectors, 259,540 rows each, about 1.2 MB
# gzip each, about 62 MB total), plus the view metadata JSON (licence evidence).
#
# Each CSV is requested with Accept-Encoding: gzip and stored gzip-compressed
# (det_<id>.csv.gz). Socrata query results are generated on the fly (no
# byte-range resume), so each file is fetched whole into a .part file with
# stall detection (no --max-time), validated semantically (exact header, exact
# pinned row count, single detector, strictly increasing 20-s starttime grid,
# integer ranges) and only then renamed. Invalid payloads are retried up to 4
# times and then fail the run. SHA-256 of every stored file goes to SHA256SUMS.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usdot_dcm_portland_i205_loop_20s_volume_speed_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
CHECK=(python3 -B -I "$RECIPE_DIR/scripts/dlcheck.py")
META_URL="https://data.transportation.gov/api/views/6bhp-rgk2.json"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. View metadata (licence evidence; not hash-pinned because Socrata rewrites view statistics).
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
  -o "$DOWNLOAD_DIR/view_metadata.json.part" "$META_URL"
"${CHECK[@]}" meta "$DOWNLOAD_DIR/view_metadata.json.part"
mv "$DOWNLOAD_DIR/view_metadata.json.part" "$DOWNLOAD_DIR/view_metadata.json"

# 2. One projected CSV per speed-trap detector.
fetch_one() {
  local det="$1" url="$2" part="$3"
  rm -f "$part" "$part.raw"
  curl -fsS -L --retry 10 --retry-delay 10 --retry-all-errors \
    --connect-timeout 60 --speed-limit 512 --speed-time 300 \
    -H 'Accept-Encoding: gzip' -o "$part.raw" "$url" </dev/null || return 1
  # Store gzip; if the server answered with identity encoding, compress locally.
  if [[ "$(head -c 2 "$part.raw" | od -An -tx1 | tr -d ' \n')" == "1f8b" ]]; then
    mv "$part.raw" "$part"
  else
    gzip -n -c "$part.raw" > "$part" && rm -f "$part.raw"
  fi
  gzip -t "$part" || return 1
  "${CHECK[@]}" csv "$part" "$det" || return 1
}

n_ok=0
: > "$DOWNLOAD_DIR/SHA256SUMS.part"
while IFS=$'\t' read -r det url fname; do
  dest="$DOWNLOAD_DIR/$fname"
  if [[ -f "$dest" ]] && "${CHECK[@]}" csv "$dest" "$det" >/dev/null 2>&1; then
    echo "cached $fname"
  else
    ok=0
    for attempt in 1 2 3 4; do
      echo "[$(date -Is)] fetching detector $det (attempt $attempt)"
      if fetch_one "$det" "$url" "$dest.part"; then ok=1; break; fi
      echo "WARN: detector $det attempt $attempt invalid or failed; retrying in 30 s"
      sleep 30
    done
    if (( ok == 0 )); then
      echo "FATAL: detector $det could not be fetched as a complete, valid export" >&2
      exit 1
    fi
    mv "$dest.part" "$dest"
  fi
  sha=$(sha256sum "$dest" | awk '{print $1}')
  printf '%s  %s\n' "$sha" "$fname" >> "$DOWNLOAD_DIR/SHA256SUMS.part"
  n_ok=$((n_ok + 1))
done < <("${CHECK[@]}" list)
mv "$DOWNLOAD_DIR/SHA256SUMS.part" "$DOWNLOAD_DIR/SHA256SUMS"

echo "detectors ok: $n_ok"
du -sb "$DOWNLOAD_DIR" | awk '{print "download bytes " $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
