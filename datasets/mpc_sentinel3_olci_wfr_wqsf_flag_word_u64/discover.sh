#!/usr/bin/env bash
# Metadata-only discovery that produced the pins in download.sh.
# For each of the six water-regime slots defined in scripts/select_granules.py
# it runs one STAC search on the Planetary Computer collection
# sentinel-3-olci-wfr-l2-netcdf (slot bbox + slot date window, descending,
# s3:saline_water >= 50, cloud cap), ranks the eligible complete frames by
# (eo:cloud_cover asc, s3:saline_water desc, id), and walks that ranking:
# for each item it HEADs the wqsf.nc blob with an anonymous SAS (Content-Length
# and Content-MD5 must equal STAC file:size / file:checksum) and reads the
# first 64 KiB to check the global attributes processing_baseline
# OL__L2M.004.01.00 and source IPF-OL-2 08.01; items with another baseline are
# skipped. The first three items that pass become ranks 1..3 of the slot.
# No NetCDF payload beyond 64 KiB per checked item is downloaded.
# Output: $DATA_DIR/logs/<id>/discover.<ts>.tsv (compare with download.sh plan).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_olci_wfr_wqsf_flag_word_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
OUT="$LOG_DIR/discover.$RUN_TS.tsv"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
export PYTHONDONTWRITEBYTECODE=1

STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3"
SELECT="$RECIPE_DIR/scripts/select_granules.py"
BASELINE="OL__L2M.004.01.00"
PROCESSOR="IPF-OL-2 08.01"
PER_SLOT=3
SAS_QS="$(curl -fsSL --max-time 60 "$SAS_ENDPOINT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"].lstrip("?"))')"

printf 'slot\titem_id\trank\tstart_utc\tabsolute_orbit\trelative_orbit\tsaline_water_pct\tland_pct\tcloud_cover_pct\tcoastal_pct\tinland_water_pct\tshape\turl\tsize_bytes\tmd5_hex\n' > "$OUT"
for slot in $(python3 "$SELECT" slots); do
  curl -fsS --max-time 120 -X POST -H 'Content-Type: application/json' -d "$(python3 "$SELECT" body "$slot")" "$STAC" -o "$WORK/search.json"
  python3 "$SELECT" rank "$slot" "$WORK/search.json" > "$WORK/rows.tsv" 2> "$WORK/eligible.txt"
  echo "slot=$slot $(cat "$WORK/eligible.txt")" >&2
  kept=0
  while IFS=$'\t' read -r s item pos st aorb rorb saline land cloud coastal inland shape url size md5; do
    [ "$kept" -lt "$PER_SLOT" ] || break
    headers="$(curl -fsSI --max-time 60 "${url}?${SAS_QS}" | tr -d '\r')"
    hsize="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-length:" {print $2}' | tail -1)"
    hmd5="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-md5:" {print $2}' | tail -1)"
    hmd5_hex="$(python3 -c 'import base64,sys; print(base64.b64decode(sys.argv[1]).hex())' "$hmd5")"
    if [ "$hsize" != "$size" ] || [ "$hmd5_hex" != "$md5" ]; then
      echo "skip $item: blob headers disagree with STAC (size $hsize vs $size, md5 $hmd5_hex vs $md5)" >&2
      continue
    fi
    curl -fsS --max-time 60 -r 0-65535 "${url}?${SAS_QS}" -o "$WORK/head.bin"
    if ! python3 - "$WORK/head.bin" "$BASELINE" "$PROCESSOR" <<'PY'
import sys
raw = open(sys.argv[1], "rb").read()
ok = raw.startswith(b"\x89HDF\r\n\x1a\n") and sys.argv[2].encode() in raw and sys.argv[3].encode() in raw
sys.exit(0 if ok else 1)
PY
    then
      echo "skip $item: header is not $BASELINE / $PROCESSOR" >&2
      continue
    fi
    kept=$((kept + 1))
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$slot" "$item" "$kept" "$st" "$aorb" "$rorb" "$saline" "$land" "$cloud" "$coastal" "$inland" "$shape" "$url" "$size" "$md5" | tee -a "$OUT"
  done < "$WORK/rows.tsv"
  if [ "$kept" -lt "$PER_SLOT" ]; then
    echo "FATAL: slot $slot has only $kept eligible items with the pinned baseline" >&2
    exit 1
  fi
done
SAS_QS=""
echo "wrote $OUT rows=$(($(wc -l < "$OUT") - 1)) bytes=$(awk -F'\t' 'NR>1 {s+=$14} END {print s}' "$OUT")"
