#!/usr/bin/env bash
# Metadata-only discovery that produced the pins in download.sh (2026-11-30).
# For each calendar month 2024-12 .. 2025-11 it runs one STAC search on the
# Planetary Computer collection sentinel-3-olci-wfr-l2-netcdf
# (s3:saline_water >= 80, eo:cloud_cover <= 20, NT timeliness), applies the
# deterministic selection in scripts/select_granules.py (3 granules per
# month, alternating 2A+1B / 1A+2B, s3:land == 0, baseline 003, spread over
# UTC time of day = longitude), then HEADs each selected chl_oc4me.nc blob
# with an anonymous SAS to confirm Content-Length and Content-MD5 agree with
# the STAC file:size / file:checksum. No NetCDF payload is downloaded.
# Output: $DATA_DIR/logs/<id>/discover.<ts>.tsv (compare with download.sh plan).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_olci_wfr_chl_oc4me_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
OUT="$LOG_DIR/discover.$RUN_TS.tsv"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3"
SAS_QS="$(curl -fsSL --max-time 60 "$SAS_ENDPOINT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"].lstrip("?"))')"

printf 'item_id\tplatform\tstart_utc\tabsolute_orbit\trelative_orbit\tsaline_water_pct\tcloud_cover_pct\tinvalid_pct\tshape\turl\tsize_bytes\tmd5_hex\n' > "$OUT"
i=0
for month in 2024-12 2025-01 2025-02 2025-03 2025-04 2025-05 2025-06 2025-07 2025-08 2025-09 2025-10 2025-11; do
  start="${month}-01"
  end="$(date -u -d "$start + 1 month" +%F)"
  body="{\"collections\":[\"sentinel-3-olci-wfr-l2-netcdf\"],\"datetime\":\"${start}T00:00:00Z/${end}T00:00:00Z\",\"limit\":1000,\"query\":{\"s3:saline_water\":{\"gte\":80},\"eo:cloud_cover\":{\"lte\":20},\"s3:processing_timeliness\":{\"eq\":\"NT\"}}}"
  curl -fsS --max-time 120 -X POST -H 'Content-Type: application/json' -d "$body" "$STAC" -o "$WORK/search.json"
  python3 "$RECIPE_DIR/scripts/select_granules.py" "$i" "$WORK/search.json" > "$WORK/rows.tsv"
  while IFS=$'\t' read -r item platform st aorb rorb saline cloud invalid shape url size md5; do
    headers="$(curl -fsSI --max-time 60 "${url}?${SAS_QS}" | tr -d '\r')"
    hsize="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-length:" {print $2}' | tail -1)"
    hmd5="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-md5:" {print $2}' | tail -1)"
    hmd5_hex="$(python3 -c 'import base64,sys; print(base64.b64decode(sys.argv[1]).hex())' "$hmd5")"
    if [ "$hsize" != "$size" ] || [ "$hmd5_hex" != "$md5" ]; then
      echo "FATAL: blob headers disagree with STAC for $item: size $hsize vs $size, md5 $hmd5_hex vs $md5" >&2
      exit 1
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$item" "$platform" "$st" "$aorb" "$rorb" "$saline" "$cloud" "$invalid" "$shape" "$url" "$size" "$md5" | tee -a "$OUT"
  done < "$WORK/rows.tsv"
  i=$((i + 1))
done
SAS_QS=""
echo "wrote $OUT rows=$(($(wc -l < "$OUT") - 1)) bytes=$(awk -F'\t' 'NR>1 {s+=$11} END {print s}' "$OUT")"
