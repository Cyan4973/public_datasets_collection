#!/usr/bin/env bash
# Fetch the 31 pinned public-domain R2R raw Sea-Bird SBE 911plus CTD BagIt
# bags (sources.tsv) and validate them: license gate on bag-info.txt before
# each fetch, exact Content-Length, then pinned tagmanifest md5, every tag
# file and payload member md5 (BagIt manifests), Payload-Oxum and SBE 9 .hex
# presence.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
BAG_DIR="$DOWNLOAD_DIR/bags"
HEAD_DIR="$DOWNLOAD_DIR/heads"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-r2r-ctd-download/1.0"
EXPECTED_BAGS=31
EXPECTED_BYTES=1335690568

mkdir -p "$BAG_DIR" "$HEAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

bag_count=0
bag_bytes=0
while IFS=$'\t' read -r cruise fileset _vessel service_url _resolved tar_bytes _oxum tagman_md5 _license; do
  [[ "$cruise" != "cruise_id" ]] || continue
  target="$BAG_DIR/${cruise}_${fileset}_ctd.tar.gz"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$tar_bytes" ]]; then
    echo "cache_hit bag=$cruise/$fileset bytes=$tar_bytes"
  else
    # License/identity gate before the full fetch: bag-info.txt and the BagIt
    # tag files are the first tar members, so a 64 KB range GET reads them.
    head_file="$HEAD_DIR/$fileset.head.gz"
    curl --fail --silent --show-error --location --max-time 120 \
      --retry 5 --retry-delay 5 --retry-all-errors \
      --user-agent "$UA" --range 0-65535 --output "$head_file" "$service_url"
    python3 -I "$RECIPE_DIR/scripts/download_check.py" head \
      --head "$head_file" --cruise "$cruise" --fileset "$fileset" --tagmanifest-md5 "$tagman_md5"
    part="$target.part"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$tar_bytes" ]]; then
      echo "oversized partial removed bag=$cruise/$fileset"
      rm -f "$part"
    fi
    if [[ -f "$part" && "$(stat -c %s "$part")" == "$tar_bytes" ]]; then
      echo "complete partial bag=$cruise/$fileset"
    else
      echo "fetch bag=$cruise/$fileset bytes=$tar_bytes url=$service_url"
      curl --fail --silent --show-error --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$service_url"
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$tar_bytes" ]]; then
      echo "size mismatch bag=$cruise/$fileset expected=$tar_bytes actual=$actual" >&2
      exit 1
    fi
    mv "$part" "$target"
  fi
  bag_count=$((bag_count + 1))
  bag_bytes=$((bag_bytes + tar_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$bag_count" == "$EXPECTED_BAGS" ]] || { echo "unexpected bag count $bag_count" >&2; exit 1; }
[[ "$bag_bytes" == "$EXPECTED_BYTES" ]] || { echo "unexpected bag bytes $bag_bytes" >&2; exit 1; }

# Full semantic validation: stream every bag (no extraction).
python3 -I "$RECIPE_DIR/scripts/download_check.py" bags \
  --bag-dir "$BAG_DIR" --sources "$RECIPE_DIR/sources.tsv" \
  --report "$DOWNLOAD_DIR/validation.tsv" --jobs 4

echo "[$(date -Is)] download done dataset=$DATASET_ID bags=$bag_count bytes=$bag_bytes"
