#!/usr/bin/env bash
# Fetch the 108 pinned Public-Domain-Mark R/V Endeavor Furuno DS-50 speed-log (SpeedLog-Furuno-VBW)
# BagIt bags (sources.tsv) from R2R and validate them (license, identity,
# every payload member's size and md5 against files.tsv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="r2r_endeavor_furuno_ds50_doppler_speedlog_water_speed_centiknot_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
BAG_DIR="$DOWNLOAD_DIR/bags"
HEAD_DIR="$DOWNLOAD_DIR/heads"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-r2r-speedlog-download/1.0"
EXPECTED_BAGS=108
EXPECTED_BYTES=319245312

mkdir -p "$BAG_DIR" "$HEAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

bag_count=0
bag_bytes=0
while IFS=$'\t' read -r cruise fileset service_url _resolved_url tar_bytes _oxum _nfiles _dbytes _depart _arrive _outside _license; do
  [[ "$cruise" != "cruise_id" ]] || continue
  target="$BAG_DIR/${cruise}_${fileset}_speedlog.tar.gz"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$tar_bytes" ]]; then
    echo "cache_hit bag=$cruise/$fileset bytes=$tar_bytes"
  else
    # License/identity gate before the full fetch: bag-info.txt is the first
    # tar member, so a 64 KB range GET reads it. Bags smaller than 64 KB do
    # not exist in this selection (the smallest is far larger).
    head_file="$HEAD_DIR/$fileset.head.gz"
    curl --fail --silent --show-error --location --max-time 120 \
      --retry 5 --retry-delay 5 --retry-all-errors \
      --user-agent "$UA" --range 0-65535 --output "$head_file" "$service_url"
    python3 -I "$RECIPE_DIR/scripts/speedlog_download_check.py" head \
      --head "$head_file" --cruise "$cruise" --fileset "$fileset" --files "$RECIPE_DIR/files.tsv"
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

# Full semantic validation: stream every bag (no extraction), re-check
# bag-info.txt, tag-manifest md5s, the exact payload member set with sizes and
# md5s pinned in files.tsv, and that each non-empty member is a VBW log.
python3 -I "$RECIPE_DIR/scripts/speedlog_download_check.py" bags \
  --bag-dir "$BAG_DIR" --sources "$RECIPE_DIR/sources.tsv" --files "$RECIPE_DIR/files.tsv" \
  --report "$DOWNLOAD_DIR/validation.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID bags=$bag_count bytes=$bag_bytes"
