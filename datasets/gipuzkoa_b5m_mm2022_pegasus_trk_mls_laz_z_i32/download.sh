#!/usr/bin/env bash
# Fetch the 63 pinned LAZ members (sources.tsv) of the b5m 2022 road
# mobile-mapping survey (lidar/2022/22_mo, ellipsoidal heights) by byte-range
# GET of each member's span inside its sheet zip, inflate each span locally and
# validate it (local header, size, CRC32 from the central directory, LAS 1.2 /
# PDRF 3 / 34-byte records / scale 0.001 / Z offset 0 / 'Leica Pegasus TRK' /
# pinned point count / pinned header Z bounds). Also fetches the GeoNetwork
# license records: the series record GFA.MM22 (whole 22_mo/ folder) and the
# per-sheet record GFA.MM22.<sheet> of every selected zip, each checked for
# CC BY 4.0 and no access/use conditions (records/records.tsv holds their
# SHA-256s). SHA-256s of the LAZ files go to download_plan.tsv.
#
# curl's -C - cannot be combined with -r (it replaces the range), so resume is
# done by hand: each attempt requests only the missing tail of the span into a
# scratch file that is then appended to the .part file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gipuzkoa_b5m_mm2022_pegasus_trk_mls_laz_z_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-b5m-mm2022/1.0"
RECORD_URL="https://b5m.gipuzkoa.eus/geonetwork/srv/api/records/GFA.MM22"
EXPECTED_TILES=63
EXPECTED_SPAN_BYTES=627592095
EXPECTED_LAZ_BYTES=627498804
MAX_ATTEMPTS=12

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# License / lineage evidence (GeoNetwork renders records on request, so content
# strings are checked, not a checksum).
# (a) Series record GFA.MM22: online resource = the whole 22_mo/ folder.
record="$DOWNLOAD_DIR/GFA.MM22.xml"
rm -f "$DOWNLOAD_DIR"/GFA.MM22.[A-Z][A-Z][0-9][0-9].xml  # stale single-sheet record of earlier revisions
curl --globoff --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 120 --user-agent "$UA" -H 'Accept: application/xml' --output "$record.part" "$RECORD_URL"
mv "$record.part" "$record"
for needle in "Ellipsoidal height. (GFA.MM22)" "CC BY 4.0" "No conditions apply to access and use" \
              "No limitations to public access" "Leica Pegasus TRK" \
              "<gmd:URL>https://b5m.gipuzkoa.eus/lidar/2022/22_mo/</gmd:URL>"; do
  grep -qF "$needle" "$record" || { echo "series record lacks: $needle" >&2; exit 1; }
done
echo "series record ok bytes=$(stat -c %s "$record") sha256=$(sha256sum "$record" | awk '{print $1}')"

# (b) Per-sheet record GFA.MM22.<sheet> of every selected zip.
RECORDS_DIR="$DOWNLOAD_DIR/records"
mkdir -p "$RECORDS_DIR"
check_sheet_record() {  # file sheet
  local f="$1" sheet="$2" needle
  [[ -s "$f" ]] || return 1
  for needle in "Ellipsoidal height. (GFA.MM22.${sheet})" "CC BY 4.0" \
                "No conditions apply to access and use" "No limitations to public access" \
                "<gmd:URL>https://b5m.gipuzkoa.eus/lidar/2022/22_mo/${sheet}_22_mo.zip</gmd:URL>"; do
    grep -qF "$needle" "$f" || { echo "record GFA.MM22.${sheet} lacks: $needle" >&2; return 1; }
  done
}
rec_tsv="$RECORDS_DIR/records.tsv"
printf 'sheet\turl\tbytes\tsha256\n' > "$rec_tsv.tmp"
rec_count=0
rec_bytes=0
while IFS=$'\t' read -r zip _rest; do
  [[ "$zip" != "zip" ]] || continue
  sheet="${zip%_22_mo.zip}"
  [[ "$sheet" != "$zip" && "$sheet" =~ ^[A-Z]{2}[0-9]{2}$ ]] || { echo "unexpected zip name $zip" >&2; exit 1; }
  rurl="https://b5m.gipuzkoa.eus/geonetwork/srv/api/records/GFA.MM22.${sheet}"
  rfile="$RECORDS_DIR/GFA.MM22.${sheet}.xml"
  if [[ -s "$rfile" ]] && check_sheet_record "$rfile" "$sheet" 2>/dev/null; then
    echo "record cache_hit GFA.MM22.${sheet}"
  else
    rm -f "$rfile"
    curl --globoff --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
      --max-time 120 --user-agent "$UA" -H 'Accept: application/xml' --output "$rfile.part" "$rurl" < /dev/null
    mv "$rfile.part" "$rfile"
    check_sheet_record "$rfile" "$sheet" || { mv "$rfile" "$rfile.invalid"; exit 1; }
  fi
  b="$(stat -c %s "$rfile")"
  printf '%s\t%s\t%s\t%s\n' "$sheet" "$rurl" "$b" "$(sha256sum "$rfile" | awk '{print $1}')" >> "$rec_tsv.tmp"
  rec_count=$((rec_count + 1))
  rec_bytes=$((rec_bytes + b))
done < "$RECIPE_DIR/sources.tsv"
[[ "$rec_count" = "$EXPECTED_TILES" ]] || { echo "unexpected sheet record count $rec_count" >&2; exit 1; }
mv "$rec_tsv.tmp" "$rec_tsv"
echo "sheet records ok count=$rec_count bytes=$rec_bytes"

fetch_span() {  # url start end_incl target
  local url="$1" start="$2" end="$3" target="$4"
  local want=$((end - start + 1)) have attempt=0
  touch "$target.part"
  while :; do
    have="$(stat -c %s "$target.part")"
    if (( have == want )); then break; fi
    if (( have > want )); then
      echo "span overrun ($have > $want); restarting $target" >&2
      : > "$target.part"
      have=0
    fi
    attempt=$((attempt + 1))
    if (( attempt > MAX_ATTEMPTS )); then
      echo "giving up on $target after $MAX_ATTEMPTS attempts ($have/$want bytes)" >&2
      return 1
    fi
    rm -f "$target.chunk"
    if curl --globoff --fail --silent --show-error --location \
         --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
         --user-agent "$UA" -r "$((start + have))-$end" --output "$target.chunk" "$url" < /dev/null; then
      :
    else
      echo "curl attempt $attempt for $target failed (rc=$?); resuming" >&2
      sleep 5
    fi
    if [[ -s "$target.chunk" ]]; then
      cat "$target.chunk" >> "$target.part"
    fi
    rm -f "$target.chunk"
  done
  mv "$target.part" "$target"
}

process_tile() {  # one sources.tsv row: fetch + inflate + validate, or accept a CRC-valid cached LAZ
  local zip="$1" member="$2" crc="$3" csize="$4" usize="$5" span_start="$6" span_end="$7"
  local points="$8" min_z="$9" max_z="${10}" url="${11}"
  local target="$TILE_DIR/$member" span="$TILE_DIR/$member.span"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$usize" ]]; then
    if python3 -I "$RECIPE_DIR/scripts/check_crc.py" "$target" "$crc"; then
      echo "cache_hit $member bytes=$usize"
      return 0
    fi
    echo "cached $member fails CRC32; refetching" >&2
  fi
  rm -f "$target"
  echo "fetch $member from $zip bytes=$((span_end - span_start + 1))"
  fetch_span "$url" "$span_start" "$span_end" "$span" || return 1
  if ! python3 -I "$RECIPE_DIR/scripts/extract_member.py" "$span" "$member" "$crc" "$csize" "$usize" \
       "$points" "$min_z" "$max_z" "$target" > /dev/null; then
    echo "invalid payload $member; span moved aside so a re-run refetches" >&2
    mv "$span" "$span.invalid"
    return 1
  fi
  rm -f "$span"
  echo "inflated $member bytes=$usize crc32=$crc"
}

# Phase 1: fetch with at most PARALLEL concurrent connections (default 4).
PARALLEL="${PARALLEL:-4}"
failed=0
running=0
while IFS=$'\t' read -r zip member crc csize usize span_start span_end data_off points min_z max_z url; do
  [[ "$zip" != "zip" ]] || continue
  [[ "$url" == "https://b5m.gipuzkoa.eus/lidar/2022/22_mo/$zip" ]] || { echo "unexpected url $url" >&2; exit 1; }
  if (( running >= PARALLEL )); then
    wait -n || failed=$((failed + 1))
    running=$((running - 1))
  fi
  process_tile "$zip" "$member" "$crc" "$csize" "$usize" "$span_start" "$span_end" \
    "$points" "$min_z" "$max_z" "$url" < /dev/null &
  running=$((running + 1))
done < "$RECIPE_DIR/sources.tsv"
while (( running > 0 )); do
  wait -n || failed=$((failed + 1))
  running=$((running - 1))
done
(( failed == 0 )) || { echo "$failed tile(s) failed; re-run to resume" >&2; exit 1; }

# Phase 2: sequential accounting and SHA-256 plan.
plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'zip\tmember\tlocal_file\tuncompressed_size\tcrc32\tpoint_count\tsha256\turl\n' > "$plan.tmp"
count=0
span_bytes=0
laz_bytes=0
while IFS=$'\t' read -r zip member crc csize usize span_start span_end data_off points min_z max_z url; do
  [[ "$zip" != "zip" ]] || continue
  target="$TILE_DIR/$member"
  [[ -s "$target" && "$(stat -c %s "$target")" = "$usize" ]] || { echo "$member missing or size mismatch" >&2; exit 1; }
  sha="$(sha256sum "$target" | awk '{print $1}')"
  echo "ok $member points=$points z=$min_z..$max_z sha256=$sha"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$zip" "$member" "tiles/$member" "$usize" "$crc" \
    "$points" "$sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  span_bytes=$((span_bytes + span_end - span_start + 1))
  laz_bytes=$((laz_bytes + usize))
done < "$RECIPE_DIR/sources.tsv"
stray="$(find "$TILE_DIR" -maxdepth 1 -type f ! -name '*_22_mo.laz' ! -name '*.invalid' | head -5)"
[[ -z "$stray" ]] || echo "note: leftover partial files: $stray"

[[ "$count" = "$EXPECTED_TILES" ]] || { echo "unexpected tile count $count" >&2; exit 1; }
[[ "$span_bytes" = "$EXPECTED_SPAN_BYTES" ]] || { echo "unexpected span bytes $span_bytes" >&2; exit 1; }
[[ "$laz_bytes" = "$EXPECTED_LAZ_BYTES" ]] || { echo "unexpected LAZ bytes $laz_bytes" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count span_bytes=$span_bytes laz_bytes=$laz_bytes"
