#!/usr/bin/env bash
# Fetch the first bulletin (YKUB01) of 115 pinned NOAA NDFD CONUS significant wave
# height files (WMO series YKUZ98, s3://noaa-ndfd-pds/wmo/waveh/, 2024-06-01 ..
# 2026-11-30, every 8th day) by HTTP range GET of bytes 0..prefix_len-1: the
# 80-byte WMO/AWIPS prefix plus exactly one GRIB2 message (~200-290 KB of an
# ~10-12 MB file). Keys and lengths are pinned in scripts/sources.tsv (from
# discover.sh). Every payload must have the pinned length (and sha256 where pinned),
# carry the YKUZ98 KWBN / YKUB01 KWBN framing, end with '7777', and fully decode
# with the pinned layout (grid 3.30 2145x1377, discipline 10 / cat 0 / param 5,
# forecast 30 min, DRS 5.2 or 5.3 with R=0 E=0 D=1 and primary missing values,
# every valid code < 255, missing fraction < 0.80).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ndfd_conus_marine_wave_height_decimetre_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/scripts/sources.tsv"
PARSER="$RECIPE_DIR/scripts/ndfd_grib2.py"
BASE="https://noaa-ndfd-pds.s3.amazonaws.com"
UA="openzl-public-datasets-ndfd-download/1.0"
EXPECTED=115

mkdir -p "$DL/bulletins" "$DL/check" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

# Liveness: one-byte range GET of the first pinned key.
first_key="$(awk -F'\t' 'NR==2{print $2}' "$SOURCES")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" \
  "$BASE/$first_key" || { echo "bucket not reachable ($first_key)" >&2; exit 1; }

valid_payload() {  # file length sha -> 0 if size / framing / 7777 / sha OK
  local f="$1" len="$2" sha="$3"
  [[ -f "$f" ]] || return 1
  [[ "$(stat -c %s "$f")" == "$len" ]] || return 1
  [[ "$(head -c 4 "$f")" == "****" ]] || return 1
  [[ "$(tail -c 4 "$f")" == "7777" ]] || return 1
  if [[ "$sha" != "-" ]]; then
    [[ "$(sha256sum "$f" | awk '{print $1}')" == "$sha" ]] || return 1
  fi
  return 0
}

TSV_TMP="$DL/bulletins.tsv.tmp"
printf 'date\tkey\tprefix_len\tsha256\turl\n' > "$TSV_TMP"
n=0
failed=0
while IFS=$'\t' read -r day key plen sha; do
  [[ "$day" == "date" || -z "$day" ]] && continue
  n=$((n + 1))
  url="$BASE/$key"
  out="$DL/bulletins/${key##*/}.ykub01"
  if valid_payload "$out" "$plen" "$sha"; then
    echo "cache_hit $day"
  else
    rm -f "$out"
    ok=0
    for attempt in 1 2 3; do
      rm -f "$out.part"
      if curl -fsS --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
          --user-agent "$UA" -r "0-$((plen - 1))" -o "$out.part" "$url"; then
        if valid_payload "$out.part" "$plen" "$sha"; then
          mv "$out.part" "$out"; ok=1; break
        fi
        echo "  invalid payload attempt=$attempt day=$day size=$(stat -c %s "$out.part") head=$(head -c 24 "$out.part" | tr -c '[:print:]' '.')"
      else
        echo "  curl failed attempt=$attempt day=$day"
      fi
      sleep $((attempt * 5))
    done
    rm -f "$out.part"
    if [[ $ok -ne 1 ]]; then echo "FAILED $day"; failed=$((failed + 1)); continue; fi
  fi

  # Semantic validation: full decode with the pinned layout asserted.
  if ! python3 -I "$PARSER" check "$out" "$day" > "$DL/check/$day.json"; then
    echo "semantic check failed for $day ($key): NDFD layout/packing changed?" >&2
    rm -f "$out" "$DL/check/$day.json"; exit 1
  fi
  if ! python3 -I -c 'import json,sys
d=json.load(open(sys.argv[1]))
ok = d["missing_fraction"] < 0.80 and d["distinct_valid_codes"] >= 3 and d["valid_max"] < 255
print("tmpl=5.%d nbits=%d groups=%d missing=%.4f valid=%s..%s distinct=%d" % (d["template"], d["nbits"], d["ngroups"], d["missing_fraction"], d["valid_min"], d["valid_max"], d["distinct_valid_codes"]))
sys.exit(0 if ok else 1)' "$DL/check/$day.json" > "$DL/check/$day.txt"; then
    echo "degenerate field for $day: $(cat "$DL/check/$day.txt")" >&2
    exit 1
  fi
  got_sha="$(sha256sum "$out" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$day" "$key" "$plen" "$got_sha" "$url" >> "$TSV_TMP"
  echo "ok $day $(cat "$DL/check/$day.txt") sha256=$got_sha"
done < "$SOURCES"

if [[ $failed -gt 0 ]]; then
  echo "[$(date -Is)] $failed bulletin(s) failed; re-run download.sh to resume" >&2
  exit 1
fi
[[ $n -eq $EXPECTED ]] || { echo "sources has $n rows, expected $EXPECTED" >&2; exit 1; }
mv "$TSV_TMP" "$DL/bulletins.tsv"
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID bulletins=$n bytes_on_disk=$total_bytes"
