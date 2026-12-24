#!/usr/bin/env bash
# Metadata-only discovery that produced the pins in download.sh (2026-12-24).
# For each calendar month 2025-12 .. 2026-11 it runs one STAC search on the
# Planetary Computer collection sentinel-3-olci-lfr-l2-netcdf (Sentinel-3A,
# descending/daytime, s3:land >= 60) and applies scripts/select_granules.py to
# two of the three longitude sectors (AMER, AFR_EUR, ASIA_AUS; the skipped
# sector rotates month by month so each sector gets 8 slots spread over the
# seasons). Rank 1 = sample, rank 2 = backup. Each selected iwv.nc blob is
# HEADed with an anonymous SAS to confirm Content-Length and Content-MD5 agree
# with the STAC file:size / file:checksum. No NetCDF payload is downloaded.
# Output: $DATA_DIR/logs/<id>/discover.<ts>.tsv (compare with download.sh plan).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_olci_lfr_iwv_water_vapour_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
OUT="$LOG_DIR/discover.$RUN_TS.tsv"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
export PYTHONDONTWRITEBYTECODE=1

STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3"
SAS_QS="$(curl -fsSL --max-time 60 "$SAS_ENDPOINT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"].lstrip("?"))')"

# Skipped sector per month, rotating AMER -> AFR_EUR -> ASIA_AUS.
MONTHS=(2025-12 2026-01 2026-02 2026-03 2026-04 2026-05 2026-06 2026-07 2026-08 2026-09 2026-10 2026-11)
SKIP=(AMER AFR_EUR ASIA_AUS)

printf 'month\tsector\titem_id\trank\tstart_utc\tabsolute_orbit\trelative_orbit\tland_pct\tcloud_cover_pct\tsaline_water_pct\tcenter_lat\tcenter_lon\tshape\turl\tsize_bytes\tmd5_hex\n' > "$OUT"
for i in "${!MONTHS[@]}"; do
  month="${MONTHS[$i]}"
  skip="${SKIP[$((i % 3))]}"
  sectors=()
  for s in AMER AFR_EUR ASIA_AUS; do [ "$s" = "$skip" ] || sectors+=("$s"); done
  start="${month}-01"
  end="$(date -u -d "$start + 1 month" +%F)"
  body="{\"collections\":[\"sentinel-3-olci-lfr-l2-netcdf\"],\"datetime\":\"${start}T00:00:00Z/${end}T00:00:00Z\",\"limit\":1000,\"query\":{\"platform\":{\"eq\":\"Sentinel-3A\"},\"sat:orbit_state\":{\"eq\":\"descending\"},\"s3:land\":{\"gte\":60}}}"
  curl -fsS --max-time 120 -X POST -H 'Content-Type: application/json' -d "$body" "$STAC" -o "$WORK/search.json"
  python3 "$RECIPE_DIR/scripts/select_granules.py" "$WORK/search.json" "$month" "${sectors[@]}" > "$WORK/rows.tsv" 2> "$WORK/eligible.txt"
  echo "month=$month $(cat "$WORK/eligible.txt")" >&2
  while IFS=$'\t' read -r m sec item rank st aorb rorb land cloud saline clat clon shape url size md5; do
    headers="$(curl -fsSI --max-time 60 "${url}?${SAS_QS}" | tr -d '\r')"
    hsize="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-length:" {print $2}' | tail -1)"
    hmd5="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-md5:" {print $2}' | tail -1)"
    hmd5_hex="$(python3 -c 'import base64,sys; print(base64.b64decode(sys.argv[1]).hex())' "$hmd5")"
    if [ "$hsize" != "$size" ] || [ "$hmd5_hex" != "$md5" ]; then
      echo "FATAL: blob headers disagree with STAC for $item: size $hsize vs $size, md5 $hmd5_hex vs $md5" >&2
      exit 1
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$m" "$sec" "$item" "$rank" "$st" "$aorb" "$rorb" "$land" "$cloud" "$saline" "$clat" "$clon" "$shape" "$url" "$size" "$md5" | tee -a "$OUT"
  done < "$WORK/rows.tsv"
done
SAS_QS=""
echo "wrote $OUT rows=$(($(wc -l < "$OUT") - 1)) bytes=$(awk -F'\t' 'NR>1 {s+=$15} END {print s}' "$OUT")"
