#!/usr/bin/env bash
# Fetch only the pinned Shape/NHDFlowline.shp local ZIP members (local header
# + raw deflate stream) from 107 USGS NHD HU8 shapefile zips by HTTP byte
# range, plus one FGDC metadata XML as license evidence. Every range request
# carries If-Match on the pinned S3 ETag, so a re-staged zip fails with 412
# instead of yielding misaligned bytes. Each member is then validated
# (local header vs pinned central-directory entry, raw inflate, CRC32,
# shapefile header with shape type 13).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="usgs_nhd_hu8_flowline_route_measure_f64"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/members"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="python3 -I $RECIPE_DIR/scripts/nhd_flowline_m.py"
BASE="https://prd-tnm.s3.amazonaws.com"
UA="openzl-public-datasets-usgs-nhd-download/1.0"
EXPECTED_SOURCES=106
EXPECTED_MEMBER_BYTES=665937784
META_KEY="StagedProducts/Hydrography/NHD/HU8/Shape/NHD_H_01010002_HU8_Shape.xml"
META_SIZE=28635
META_MD5="e11a3a23f1cead4b625bd46241246062"

mkdir -p "$MEMBER_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# liveness: one-byte range GET
curl -fsSL --max-time 60 -A "$UA" -r 0-0 -o /dev/null "$BASE/$META_KEY"

# --- license evidence (FGDC metadata, MD5 = single-part S3 ETag) ----------
meta="$DOWNLOAD_DIR/NHD_H_01010002_HU8_Shape.xml"
if [[ ! -s "$meta" ]] || [[ "$(stat -c %s "$meta")" != "$META_SIZE" ]]; then
  curl -fsSL --retry 5 --retry-delay 5 --max-time 300 -A "$UA" -o "$meta.part" "$BASE/$META_KEY"
  mv "$meta.part" "$meta"
fi
[[ "$(stat -c %s "$meta")" == "$META_SIZE" ]] || { echo "metadata size mismatch" >&2; exit 1; }
echo "$META_MD5  $meta" | md5sum --check --status || { echo "metadata md5 mismatch" >&2; exit 1; }
grep -q "<accconst>None</accconst>" "$meta" || { echo "metadata lacks accconst None" >&2; exit 1; }
grep -q "<useconst>None" "$meta" || { echo "metadata lacks useconst None" >&2; exit 1; }
echo "license_metadata_ok $META_KEY"

# --- flowline members -----------------------------------------------------
count=0
bytes=0
while IFS=$'\t' read -r hu8 hu2 key zip_size etag last_modified member_name lho data_off cs us crc rs re mbytes; do
  [[ "$hu8" == "hu8" ]] && continue
  target="$MEMBER_DIR/NHD_H_${hu8}_NHDFlowline.shp.zipmember"
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$mbytes" ]]; then
    echo "cache_hit hu8=$hu8 bytes=$mbytes"
  else
    part="$target.part"
    attempt=0
    while :; do
      have=0
      [[ -f "$part" ]] && have="$(stat -c %s "$part")"
      if (( have > mbytes )); then rm -f "$part"; have=0; fi
      (( have == mbytes )) && break
      attempt=$((attempt + 1))
      (( attempt <= 12 )) || { echo "giving up hu8=$hu8 after $attempt attempts" >&2; exit 1; }
      echo "fetch hu8=$hu8 range=$((rs + have))-$re (have=$have of $mbytes) attempt=$attempt"
      # manual resume: request only the missing tail of the member range and
      # append; If-Match pins the object version (412 on a changed zip).
      # No curl --retry here: each attempt writes a fresh chunk file whose
      # bytes (a valid in-order prefix even when interrupted) are appended.
      chunk="$target.chunk"
      rm -f "$chunk"
      if ! curl -fsS --connect-timeout 30 --speed-limit 1024 --speed-time 120 -A "$UA" \
          -H "If-Match: \"$etag\"" -r "$((rs + have))-$re" -o "$chunk" "$BASE/$key"; then
        echo "curl interrupted hu8=$hu8; resuming" >&2
        sleep 5
      fi
      [[ -f "$chunk" ]] && cat "$chunk" >> "$part" && rm -f "$chunk"
    done
    mv "$part" "$target"
  fi
  [[ "$(stat -c %s "$target")" == "$mbytes" ]] || { echo "size mismatch hu8=$hu8" >&2; exit 1; }
  $PY validate-member --sources "$SOURCES" --hu8 "$hu8" --path "$target"
  count=$((count + 1))
  bytes=$((bytes + mbytes))
done < "$SOURCES"

# drop generated members no longer declared in sources.tsv (e.g. a unit
# removed by the edition filter after an earlier download)
for f in "$MEMBER_DIR"/*.zipmember; do
  [[ -e "$f" ]] || continue
  h="$(basename "$f")"; h="${h#NHD_H_}"; h="${h%%_*}"
  if ! cut -f1 "$SOURCES" | grep -qx "$h"; then
    echo "removing undeclared member $f"
    rm -f "$f"
  fi
done

[[ "$count" == "$EXPECTED_SOURCES" ]] || { echo "unexpected source count $count" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_MEMBER_BYTES" ]] || { echo "unexpected member bytes $bytes" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$count bytes=$bytes"
