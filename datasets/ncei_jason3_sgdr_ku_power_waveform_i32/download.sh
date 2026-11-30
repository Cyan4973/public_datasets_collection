#!/usr/bin/env bash
# Download the 24 pinned Jason-3 GDR-G S-GDR pass files listed in sources.tsv
# from NOAA NCEI (anonymous HTTPS, Apache static files with Range support).
#
# Per file:
#   1. HEAD (with -L): Content-Length must equal the pin.  If the ETag differs
#      from the pin, any partial .part file is discarded before resuming (the
#      object may have been replaced); content checks below stay authoritative.
#   2. curl -C - into <name>.part with stall-based limits (no --max-time).
#   3. Accept only if size matches, the SHA-256 matches the pin (when pinned),
#      and scripts/jason3_wf.py check-file passes: HDF5 parse, product-version
#      attributes (Jason-3, Poseidon-3B, "GDR - Expertise dataset", Processing
#      Baseline G v1.01, L2 library V7.3p2, Processing Pilot 7.2.0, cycle and
#      pass), /data_20/ku/power_waveform int32 LE (n_rows x 104, deflate
#      only), full decode, fill-policy and value checks.
#   Then rename to <name>.  Observed SHA-256 digests go to sha256.observed.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ncei_jason3_sgdr_ku_power_waveform_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://www.ncei.noaa.gov/data/oceans/jason3/gdr_g/s_gdr"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/jason3_wf.py"
MAX_TRIES=5
UA="openzl-public-datasets-jason3/1.0"

mkdir -p "$DOWNLOAD_DIR/nc" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$PY" selftest

OBSERVED="$DOWNLOAD_DIR/sha256.observed.tsv"
: > "$OBSERVED.tmp"

record_ok() {  # $1 = present|fetched, $2 = check-file output line "ok <name> sha256=<hex> ..."
  echo "$1 $2"
  local name sha
  name="$(echo "$2" | awk '{print $2}')"
  sha="$(echo "$2" | sed -n 's/.*sha256=\([0-9a-f]\{64\}\).*/\1/p')"
  printf '%s\t%s\n' "$name" "$sha" >> "$OBSERVED.tmp"
}

while IFS=$'\t' read -r cycle pass name size etag _lm _rows _sha; do
  out="$DOWNLOAD_DIR/nc/$name"
  url="$BASE/cycle$cycle/$name"
  if [ -f "$out" ]; then
    if line="$(python3 -I "$PY" check-file --sources "$SOURCES" --file "$out" --name "$name")"; then
      record_ok present "$line"
      continue
    fi
    echo "discarding invalid local copy of $name"
    rm -f "$out"
  fi
  ok=0
  for try in $(seq 1 "$MAX_TRIES"); do
    head="$(curl -fsSIL --retry 5 --retry-delay 5 --retry-all-errors --max-time 60 \
      --user-agent "$UA" "$url" | tr -d '\r')" || { echo "HEAD failed for $name"; sleep 15; continue; }
    rsize="$(echo "$head" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
    retag="$(echo "$head" | awk 'tolower($1)=="etag:"{v=$2} END{print v}' | tr -d '"')"
    if [ "$rsize" != "$size" ]; then
      echo "FATAL: $name upstream Content-Length $rsize != pinned $size (object changed upstream)" >&2
      exit 1
    fi
    if [ "$retag" != "$etag" ]; then
      echo "WARNING: $name ETag $retag != pinned $etag; restarting from zero"
      rm -f "$out.part"
    fi
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
      rm -f "$out.part"
    fi
    echo "[$(date -Is)] fetch $name try=$try size=$size have=$( [ -f "$out.part" ] && stat -c %s "$out.part" || echo 0)"
    if [ "$( [ -f "$out.part" ] && stat -c %s "$out.part" || echo 0)" != "$size" ]; then
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --silent --show-error --user-agent "$UA" --output "$out.part" "$url" || {
          echo "curl failed for $name (try $try); will resume"; sleep 10; continue; }
    fi
    if [ "$(stat -c %s "$out.part")" != "$size" ]; then
      echo "size mismatch after transfer for $name; resuming"
      continue
    fi
    if line="$(python3 -I "$PY" check-file --sources "$SOURCES" --file "$out.part" --name "$name")"; then
      mv "$out.part" "$out"
      record_ok fetched "$line"
      ok=1
      break
    fi
    echo "content validation failed for $name; discarding and refetching"
    rm -f "$out.part"
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid copy of $name after $MAX_TRIES tries" >&2
    exit 1
  fi
done < <(tail -n +2 "$SOURCES")

mv "$OBSERVED.tmp" "$OBSERVED"
count="$(find "$DOWNLOAD_DIR/nc" -maxdepth 1 -name '*.nc' | wc -l)"
expected="$(tail -n +2 "$SOURCES" | grep -c .)"
if [ "$count" != "$expected" ]; then
  echo "FATAL: expected $expected files, found $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
