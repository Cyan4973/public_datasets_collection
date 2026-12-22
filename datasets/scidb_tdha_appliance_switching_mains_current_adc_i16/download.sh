#!/usr/bin/env bash
# Download a bounded leading slice of every TDHA session CSV (ScienceDB
# 10.57760/sciencedb.13172, version V6, CC BY 4.0) by HTTP range requests,
# without fetching the 31 MB - 4.65 GB per-appliance ZIP archives.
#
# 1. Fetch the anonymous getAllUrl V6 listing and require every pinned
#    archive URL (archives.tsv) to appear; fetch the DataCite record and
#    require version V6 and rightsIdentifier cc-by-4.0; fetch README(en).md
#    and check its pinned SHA-256.
# 2. For each of the 22 archives, range-GET the last 64 KiB (206 with the
#    pinned total size), parse the classic or ZIP64 EOCD and the central
#    directory, and require the derived tables to equal archives.tsv and
#    members.tsv byte for byte (central-directory SHA-256 included).
# 3. For each archive with event-label members, range-GET the contiguous
#    block of *_sign_N.csv members, inflate each fully and check its CRC-32.
# 4. For each of the 89 session CSVs, range-GET its local header plus
#    1,024 bytes of slack plus exactly 8 MiB of DEFLATE data, then decode the
#    slice (header row, row ids, Channel 1/2, Rate 1024, 1,024 integers per
#    row, int16 range, >= 1,000 complete current cycles). Invalid slices are
#    deleted and the run fails.
# Re-runs skip validated files; FORCE_DOWNLOAD=1 starts over.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="scidb_tdha_appliance_switching_mains_current_adc_i16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/tdha_tool.py"
ARCHIVES="$RECIPE_DIR/archives.tsv"
MEMBERS="$RECIPE_DIR/members.tsv"
LISTING_URL="https://www.scidb.cn/api/gin-sdb-filetree/getAllUrl?dataSetId=876623ff38634ccb8426b07146720914&version=V6"
DATACITE_URL="https://api.datacite.org/dois/10.57760/sciencedb.13172"
README_URL="https://download.scidb.cn/download?fileId=0e9d85bbd7d8f13e25f379b7cac380c2&path=/V6/README(en).md&fileName=README%28en%29.md"
README_SHA256="c1eba60f7c0edb3fc265338a450bdaa82ebd7b88b33d4278106439ec46ab1643"
TAIL_BYTES=65536
EXPECTED_PREFIXES=89

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DL/meta" "$DL/tails" "$DL/signs" "$DL/prefix"
fi
mkdir -p "$DL/meta" "$DL/tails" "$DL/signs" "$DL/prefix"

CURL_COMMON=(-fsS -L --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60
  --speed-limit 1024 --speed-time 120)

small_get() {  # url out max_bytes
  local url="$1" out="$2" max="$3"
  curl "${CURL_COMMON[@]}" --max-time 300 --max-filesize "$max" -o "$out.part" "$url"
  mv "$out.part" "$out"
}

# range_get url start end total out: exact 206 range into out (atomic).
range_get() {
  local url="$1" start="$2" end="$3" total="$4" out="$5" attempt
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part" "$out.headers"
    if curl "${CURL_COMMON[@]}" -r "$start-$end" -D "$out.headers" -o "$out.part" "$url" \
      && python3 -I "$TOOL" check-range --headers "$out.headers" --body "$out.part" \
        --start "$start" --end "$end" --total "$total"; then
      mv "$out.part" "$out"
      rm -f "$out.headers"
      return 0
    fi
    echo "range attempt $attempt failed for $out; retrying in $((attempt * 15)) s" >&2
    sleep $((attempt * 15))
  done
  rm -f "$out.part" "$out.headers"
  echo "FATAL: range $start-$end of $url failed" >&2
  return 1
}

# 1. Listing, license record, dataset README.
small_get "$LISTING_URL" "$DL/meta/getAllUrl_V6.txt" 1000000
python3 -I "$TOOL" check-listing --listing "$DL/meta/getAllUrl_V6.txt" --archives "$ARCHIVES"
small_get "$DATACITE_URL" "$DL/meta/datacite.json" 5000000
python3 -I "$TOOL" check-datacite --json "$DL/meta/datacite.json"
small_get "$README_URL" "$DL/meta/README_en.md" 1000000
got="$(sha256sum "$DL/meta/README_en.md" | cut -d' ' -f1)"
[ "$got" = "$README_SHA256" ] || { echo "FATAL: README(en).md sha256 $got != $README_SHA256" >&2; exit 1; }

# 2. Archive tails -> central directories -> pinned tables.
while IFS=$'\t' read -r archive file_id size _rest; do
  [ "$archive" = "archive" ] && continue
  url="https://download.scidb.cn/download?fileId=$file_id&path=/V6/$archive&fileName=$archive"
  out="$DL/tails/$archive.tail"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$TAIL_BYTES" ]; then continue; fi
  range_get "$url" "$((size - TAIL_BYTES))" "$((size - 1))" "$size" "$out"
done < "$ARCHIVES"
python3 -I "$TOOL" derive --tails-dir "$DL/tails" --archives "$ARCHIVES" \
  --out-archives "$DL/meta/derived_archives.tsv" --out-members "$DL/meta/derived_members.tsv"
python3 -I "$TOOL" compare --derived-archives "$DL/meta/derived_archives.tsv" \
  --derived-members "$DL/meta/derived_members.tsv" --archives "$ARCHIVES" --members "$MEMBERS"

# 3. Event-label (sign) members, CRC-32 checked.
python3 -I "$TOOL" plan --archives "$ARCHIVES" --members "$MEMBERS" --what signs > "$DL/meta/sign_plan.tsv"
while IFS=$'\t' read -r archive start end total url; do
  stem="${archive%.zip}"
  block="$DL/signs/$stem.signblock"
  if [ ! -s "$block" ] || [ "$(wc -c < "$block" | tr -d ' ')" != "$((end - start + 1))" ]; then
    range_get "$url" "$start" "$end" "$total" "$block"
  fi
  python3 -I "$TOOL" extract-signs --members "$MEMBERS" --archive "$archive" --block "$block" \
    --block-start "$start" --out-dir "$DL/signs/$stem"
done < "$DL/meta/sign_plan.tsv"

# 4. Leading slices of the 89 session CSVs.
python3 -I "$TOOL" plan --archives "$ARCHIVES" --members "$MEMBERS" --what prefix > "$DL/meta/prefix_plan.tsv"
fetched=0
cached=0
while IFS=$'\t' read -r archive member start end total url rel; do
  out="$DL/prefix/$rel"
  mkdir -p "$(dirname "$out")"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$((end - start + 1))" ] && [ -e "$out.ok" ]; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out.ok"
  range_get "$url" "$start" "$end" "$total" "$out"
  if ! python3 -I "$TOOL" check-prefix --members "$MEMBERS" --archive "$archive" --member "$member" --file "$out"; then
    rm -f "$out"
    echo "FATAL: invalid slice for $member" >&2
    exit 1
  fi
  touch "$out.ok"
  fetched=$((fetched + 1))
done < "$DL/meta/prefix_plan.tsv"
count="$(find "$DL/prefix" -name '*.prefix' | wc -l | tr -d ' ')"
echo "prefixes fetched=$fetched cached=$cached present=$count"
if [ "$count" != "$EXPECTED_PREFIXES" ]; then
  echo "FATAL: expected $EXPECTED_PREFIXES prefix files, found $count" >&2
  exit 1
fi
du -sb "$DL" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
