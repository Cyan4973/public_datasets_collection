#!/usr/bin/env bash
# Fetch the 104 pinned PDM-1.0 / CC0-1.0 R/V Endeavor Knudsen 320B/R singlebeam
# (SingleBeam-Knudsen-PKEL99, R2R format 100171) BagIt bags (sources.tsv) from
# R2R and validate them (license, model, format, identity, 12.0kHz / 5.00 /
# 1500 $PKEL99 configuration, every payload member's size and md5 against
# files.tsv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="r2r_endeavor_knudsen320br_singlebeam_water_depth_cm_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
BAG_DIR="$DOWNLOAD_DIR/bags"
HEAD_DIR="$DOWNLOAD_DIR/heads"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-r2r-singlebeam-download/1.0"
EXPECTED_BAGS=104
EXPECTED_BYTES=362958793

mkdir -p "$BAG_DIR" "$HEAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

bag_count=0
bag_bytes=0
while IFS=$'\t' read -r cruise fileset service_url _resolved_url tar_bytes _oxum _nfiles _dbytes _depart _arrive _outside _license; do
  [[ "$cruise" != "cruise_id" ]] || continue
  target="$BAG_DIR/${cruise}_${fileset}_singlebeam.tar.gz"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$tar_bytes" ]]; then
    echo "cache_hit bag=$cruise/$fileset bytes=$tar_bytes"
  else
    # License/identity/layout gate before the full fetch: bag-info.txt,
    # file-info.txt and the start of the first log are the first tar members,
    # so a 64 KB range GET reads them (the smallest pinned bag is 112 KB). The
    # service sometimes answers HTTP 200 'ERROR: file not readable' instead of
    # redirecting; retry the head a few times before failing.
    head_file="$HEAD_DIR/$fileset.head.gz"
    head_ok=0
    for attempt in 1 2 3 4 5 6; do
      curl --fail --silent --show-error --location --max-time 120 \
        --retry 5 --retry-delay 5 --retry-all-errors \
        --user-agent "$UA" --range 0-65535 --output "$head_file" "$service_url" || true
      if [[ -s "$head_file" && "$(head -c 2 "$head_file" | od -An -tx1 | tr -d ' \n')" == "1f8b" ]]; then
        head_ok=1
        break
      fi
      echo "head not gzip (attempt $attempt) bag=$cruise/$fileset: $(head -c 120 "$head_file" 2>/dev/null | tr -cd '[:print:]')"
      sleep $((attempt * 10))
    done
    [[ "$head_ok" == 1 ]] || { echo "head unavailable bag=$cruise/$fileset" >&2; exit 1; }
    python3 -I "$RECIPE_DIR/scripts/sbes_download_check.py" head \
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
      fetched=0
      for attempt in 1 2 3 4 5; do
        prev="$(stat -c %s "$part" 2>/dev/null || echo 0)"
        curl --fail --silent --show-error --location --continue-at - \
            --retry 10 --retry-delay 5 --retry-all-errors \
            --speed-limit 1024 --speed-time 120 \
            --user-agent "$UA" --output "$part" "$service_url" || true
        # A non-redirected HTTP 200 'ERROR: file not readable ...' text body
        # would be appended to the partial: cut it off again.
        if [[ -f "$part" && "$(tail -c +"$((prev + 1))" "$part" | head -c 6)" == "ERROR:" ]]; then
          echo "service error body removed bag=$cruise/$fileset: $(tail -c +"$((prev + 1))" "$part" | head -c 100 | tr -cd '[:print:]')"
          truncate -s "$prev" "$part"
        fi
        if [[ -f "$part" && "$(stat -c %s "$part")" == "$tar_bytes" ]]; then fetched=1; break; fi
        size_now="$(stat -c %s "$part" 2>/dev/null || echo 0)"
        echo "fetch incomplete (attempt $attempt) bag=$cruise/$fileset size=$size_now"
        if [[ "$size_now" -gt "$tar_bytes" ]] || \
           ! head -c 2 "$part" 2>/dev/null | od -An -tx1 | tr -d ' \n' | grep -q '^1f8b$'; then
          echo "discarding invalid partial bag=$cruise/$fileset"
          rm -f "$part"
        fi
        sleep $((attempt * 15))
      done
      [[ "$fetched" == 1 ]] || { echo "fetch failed bag=$cruise/$fileset" >&2; exit 1; }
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
# md5s pinned in files.tsv, and the $PKEL99 12.0kHz configuration of the logs.
python3 -I "$RECIPE_DIR/scripts/sbes_download_check.py" bags \
  --bag-dir "$BAG_DIR" --sources "$RECIPE_DIR/sources.tsv" --files "$RECIPE_DIR/files.tsv" \
  --report "$DOWNLOAD_DIR/validation.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID bags=$bag_count bytes=$bag_bytes"
