#!/usr/bin/env bash
# Fetch the licence evidence (PDOK Atom feed + NGR CSW record), the GeoTOP
# OPeNDAP .das/.dds, and, for every pinned x index (0, 25, ..., 2625), one
# DAP4 subset response per variable (lithok, kans_5) holding the complete
# N-S vertical model plane [x][0..2810][0..312] as Int16.
#
# Never GET geotop.nc itself: the server ignores Range headers on the 14 GB
# file. Only per-plane OPeNDAP subsets are requested. curl -g keeps the
# constraint brackets literal. Every payload is decoded and validated
# (DAP4 chunk framing, CRC32, dims, model version, value domain); the server
# occasionally answers 200 with an empty body, so invalid payloads are retried.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tno_bro_geotop_v161_lithoclass_voxel_sections_i8"
BASE="https://www.dinodata.nl/opendap/GeoTOP/geotop.nc"
ATOM="https://service.pdok.nl/tno/bro-geotop/atom/index.xml"
CSW="https://www.nationaalgeoregister.nl/geonetwork/srv/dut/csw?service=CSW&version=2.0.2&request=GetRecordById&outputschema=http://www.isotc211.org/2005/gmd&elementsetname=full&id=7D35598D-DFBF-C64D-0F1A-92A80A45EB14"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-geotop/1.0"
PY="python3 -I $RECIPE_DIR/scripts/geotop.py"
SLEEP_BETWEEN="${GEOTOP_SLEEP:-1}"

mkdir -p "$DL/planes" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/dap4.py" selftest

fetch() {
  # fetch <url> <dest>: stall-bounded transfer (no hard max-time). OPeNDAP
  # responses are generated on the fly (~1.76 MB each), so they are refetched
  # whole rather than range-resumed.
  local url="$1" dest="$2"
  rm -f "$dest.part"
  curl -g --fail --silent --show-error --location \
    --retry 10 --retry-delay 10 --retry-all-errors \
    --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$dest.part" "$url" || { rm -f "$dest.part"; return 1; }
  mv "$dest.part" "$dest"
}

fetch_small() {
  local url="$1" dest="$2" attempt
  for attempt in 1 2 3 4 5; do
    if fetch "$url" "$dest" && [ -s "$dest" ]; then return 0; fi
    echo "retry $(basename "$dest") attempt=$attempt"
    rm -f "$dest"
    sleep $((attempt * 10))
  done
  return 1
}

# Licence evidence and model metadata are always refreshed.
fetch_small "$ATOM" "$DL/atom.xml" || { echo "FATAL: cannot fetch PDOK Atom feed" >&2; exit 1; }
fetch_small "$CSW" "$DL/csw.xml" || { echo "FATAL: cannot fetch NGR CSW record" >&2; exit 1; }
fetch_small "$BASE.das" "$DL/geotop.nc.das" || { echo "FATAL: cannot fetch .das" >&2; exit 1; }
fetch_small "$BASE.dds" "$DL/geotop.nc.dds" || { echo "FATAL: cannot fetch .dds" >&2; exit 1; }
$PY check-meta "$DL"

mapfile -t XS < <($PY planes)
echo "planes=${#XS[@]} vars=lithok,kans_5"
[ "${#XS[@]}" = 106 ] || { echo "FATAL: expected 106 pinned planes" >&2; exit 1; }

i=0
total=0
for xi in "${XS[@]}"; do
  i=$((i + 1))
  for var in lithok kans_5; do
    dest="$DL/planes/${var}_x$(printf '%04d' "$xi").dap"
    url="$BASE.dap?dap4.ce=/${var}[${xi}:1:${xi}][0:1:2810][0:1:312]"
    ok=0
    msg=""
    for attempt in 1 2 3 4 5 6; do
      if [ -s "$dest" ]; then
        rc=0
        msg="$($PY check-plane "$dest" "$var" "$xi" 2>&1)" || rc=$?
        if [ "$rc" = 0 ]; then ok=1; break; fi
        if [ "$rc" = 3 ]; then echo "FATAL: $msg" >&2; exit 1; fi
        echo "refetch $var x=$xi attempt=$attempt ($msg)"
      fi
      rm -f "$dest"
      [ "$attempt" = 6 ] && break
      sleep "$SLEEP_BETWEEN"
      fetch "$url" "$dest" || { echo "fetch failed $var x=$xi attempt=$attempt"; sleep $((attempt * 20)); }
      [ -s "$dest" ] || { rm -f "$dest"; sleep $((attempt * 5)); }
    done
    if [ "$ok" != 1 ]; then
      echo "FATAL: could not obtain a valid $var plane x=$xi" >&2
      exit 1
    fi
    sz="$(wc -c < "$dest" | tr -d ' ')"
    total=$((total + sz))
    echo "[$i/${#XS[@]}] $var x=$xi bytes=$sz $msg"
  done
done

echo "planes_ok=$i plane_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
