#!/usr/bin/env bash
# Download the pinned LROC NAC DTM confidence maps (NAC_DTM_<SITE>_CONF.IMG) listed in
# sources.tsv, plus each site's README.TXT (confidence code table) and PDS4 CONF label
# (md5 provenance), from the NASA PDS Imaging Node LROC RDR store (anonymous HTTPS).
# Resumable: curl -C - into .part files, stall-based abort, no --max-time on big files.
# Then validates every file semantically (size, md5, PDS3 label layout, product version,
# README code table, value alphabet) and writes download_plan.tsv with sha256.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lroc_nac_dtm_socet_confidence_codes_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL="$DATA_ROOT/downloads/$DATASET_ID"
BASE="https://pds.mcp.nasa.gov/data/store/img/lunar_reconnaissance_orbiter/pds4/lroc/lro-l-lroc-5-rdr/LROLRC_2001/DATA/SDP/NAC_DTM"

mkdir -p "$LOG_DIR" "$DL/conf" "$DL/readme" "$DL/pds4_labels"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL_BIG=(curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120)
CURL_SMALL=(curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 300)

fetch_small() {  # url target
  local url="$1" target="$2"
  if [[ -s "$target" ]]; then return 0; fi
  "${CURL_SMALL[@]}" -o "$target.part" "$url"
  mv -f "$target.part" "$target"
}

n=0
total=0
while IFS=$'\t' read -r site size md5 _rest; do
  [[ "$site" == "site" || -z "$site" ]] && continue
  url="$BASE/$site/NAC_DTM_${site}_CONF.IMG"
  target="$DL/conf/NAC_DTM_${site}_CONF.IMG"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "have $site ($size bytes)"
  else
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$size" ]]; then
      echo "partial file of $site already full size; checking md5"
    else
      echo "fetch $site ($size bytes) $url"
      "${CURL_BIG[@]}" -o "$target.part" "$url"
    fi
    got="$(stat -c %s "$target.part")"
    if [[ "$got" != "$size" ]]; then
      echo "ERROR $site: got $got bytes, expected $size" >&2
      exit 1
    fi
    got_md5="$(md5sum "$target.part" | cut -d' ' -f1)"
    if [[ "$got_md5" != "$md5" ]]; then
      echo "ERROR $site: md5 $got_md5 != pinned $md5" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv -f "$target.part" "$target"
  fi
  fetch_small "$BASE/$site/NAC_DTM_${site}_README.TXT" "$DL/readme/NAC_DTM_${site}_README.TXT"
  fetch_small "$BASE/$site/NAC_DTM_${site}_CONF.xml" "$DL/pds4_labels/NAC_DTM_${site}_CONF.xml"
  n=$((n + 1))
  total=$((total + size))
done < "$RECIPE_DIR/sources.tsv"
echo "files=$n conf_bytes=$total"

python3 -I "$RECIPE_DIR/scripts/lroc_conf.py" check-download --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
