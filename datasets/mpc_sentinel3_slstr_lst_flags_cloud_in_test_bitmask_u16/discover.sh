#!/usr/bin/env bash
# Metadata-only discovery that produced the pins in download.sh (2026-12-22).
# For each calendar month 2023-07 .. 2025-06 it runs one STAC search on the
# Planetary Computer collection sentinel-3-slstr-lst-l2-netcdf (Sentinel-3A,
# descending/daytime, 15 <= eo:cloud_cover <= 85, bbox lat -62..62), applies
# the deterministic per-(month, latitude band) ranking in
# scripts/select_granules.py (rank 1 = sample, ranks 2..3 = backups), then
# HEADs each selected flags_in.nc blob with an anonymous SAS to confirm that
# Content-Length and Content-MD5 agree with the STAC file:size /
# file:checksum. No NetCDF payload is downloaded.
# Output: $DATA_DIR/logs/<id>/discover.<ts>.tsv (same columns as the plan in
# download.sh).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_slstr_lst_flags_cloud_in_test_bitmask_u16"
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
SAS_TS=$(date +%s)

printf 'month\tband\trank\titem_id\tstart_utc\tabsolute_orbit\trelative_orbit\tcenter_lat\tland_pct\tcloud_cover_pct\tshape\turl\tsize_bytes\tmd5_hex\n' > "$OUT"
month="2023-07"
while [ "$month" != "2025-07" ]; do
  start="${month}-01"
  end="$(date -u -d "$start + 1 month" +%F)"
  body="{\"collections\":[\"sentinel-3-slstr-lst-l2-netcdf\"],\"datetime\":\"${start}T00:00:00Z/${end}T00:00:00Z\",\"bbox\":[-180,-62,180,62],\"limit\":1000,\"query\":{\"platform\":{\"eq\":\"Sentinel-3A\"},\"sat:orbit_state\":{\"eq\":\"descending\"},\"eo:cloud_cover\":{\"gte\":15,\"lte\":85}}}"
  curl -fsS --retry 5 --retry-all-errors --max-time 180 -X POST -H 'Content-Type: application/json' -d "$body" "$STAC" -o "$WORK/search.json"
  python3 "$RECIPE_DIR/scripts/select_granules.py" "$WORK/search.json" "$month" > "$WORK/rows.tsv" 2> "$WORK/eligible.txt"
  echo "month=$month $(cat "$WORK/eligible.txt")" >&2
  while IFS=$'\t' read -r m band rank item st aorb rorb lat land cloud shape url size md5; do
    if [ $(( $(date +%s) - SAS_TS )) -gt 1800 ]; then
      SAS_QS="$(curl -fsSL --max-time 60 "$SAS_ENDPOINT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"].lstrip("?"))')"
      SAS_TS=$(date +%s)
    fi
    headers="$(curl -fsSI --retry 3 --max-time 60 "${url}?${SAS_QS}" | tr -d '\r')"
    hsize="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-length:" {print $2}' | tail -1)"
    hmd5="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-md5:" {print $2}' | tail -1)"
    hmd5_hex="$(python3 -c 'import base64,sys; print(base64.b64decode(sys.argv[1]).hex())' "$hmd5")"
    if [ "$hsize" != "$size" ] || [ "$hmd5_hex" != "$md5" ]; then
      echo "FATAL: blob headers disagree with STAC for $item: size $hsize vs $size, md5 $hmd5_hex vs $md5" >&2
      exit 1
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$m" "$band" "$rank" "$item" "$st" "$aorb" "$rorb" "$lat" "$land" "$cloud" "$shape" "$url" "$size" "$md5" >> "$OUT"
  done < "$WORK/rows.tsv"
  month="$(date -u -d "$start + 1 month" +%Y-%m)"
done
SAS_QS=""
echo "wrote $OUT rows=$(($(wc -l < "$OUT") - 1)) bytes=$(awk -F'\t' 'NR>1 {s+=$13} END {print s}' "$OUT")"
