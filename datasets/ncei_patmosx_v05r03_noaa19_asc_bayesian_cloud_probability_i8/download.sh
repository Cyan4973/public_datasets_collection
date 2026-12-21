#!/usr/bin/env bash
# Fetch, by HTTP byte ranges, only the bytes of the 53 pinned PATMOS-x v05r03
# NOAA-19 ascending daily granules (sources.tsv) that are needed to decode the
# `cloud_probability` variable, plus the NCEI ISO record of the collection as
# license/provenance evidence.
#
# Each granule is a 183-189 MB NetCDF4/HDF5 file, but cloud_probability only
# needs about 3.8 MB of it: the metadata prefix (first 1 MiB), the 8 KiB
# version-1 B-tree node that indexes the 50 chunks, and the 50 deflated
# 361x361 chunks (about 2.7 MB, two contiguous runs).  Per granule:
#   1. HEAD: Content-Length and ETag must equal the pins in sources.tsv
#      (fatal otherwise: the object changed upstream).
#   2. Loop (at most 8 rounds): scripts/patmosx_cp.py plan reads the ranges
#      already on disk (no network I/O in Python) and prints the next ranges
#      it needs (`need <start> <end>`) or `complete`.  Each range is fetched
#      with curl -r, `If-Range: "<pinned ETag>"` and --max-filesize, so a
#      changed object (HTTP 200 full body) is refused.  Only HTTP 206 with
#      exactly the requested length is accepted; the .part file is then
#      renamed to <name>.ranges/<start>-<end>.bin.
#   3. scripts/patmosx_cp.py check: decode with coverage enforcement (no read
#      may touch an unfetched byte), checksummed HDF5 metadata, global and
#      variable attributes (platform NOAA-19, DATA_NODE asc, v05r03, license
#      string, date), 50 chunks at the expected grid offsets, each inflating
#      to 361x361 bytes, plus the fill / top-code / distinct-code profile.
# Ranges are small (<= 2.1 MB), so a failed range is refetched whole.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ncei_patmosx_v05r03_noaa19_asc_bayesian_cloud_probability_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://www.ncei.noaa.gov/data/avhrr-reflectance-cloud-properties-patmos-extended/access/2015"
ISO_URL="https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ncdc:C00837/xml"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/patmosx_cp.py"
UA="openzl-public-datasets-patmosx/1.0"
MAX_ROUNDS=8
MAX_TRIES=5

mkdir -p "$DOWNLOAD_DIR/docs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$PY" selftest

# 1. License / provenance evidence: NCEI ISO 19115-2 record of the PATMOS-x v5.3 CDR.
iso="$DOWNLOAD_DIR/docs/ncei_iso_C00837.xml"
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 --max-filesize 20000000 \
  --user-agent "$UA" -o "$iso.part" "$ISO_URL"
mv "$iso.part" "$iso"
python3 -I - "$iso" <<'PY'
import re
import sys
from pathlib import Path

text = re.sub(r"\s+", " ", Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace"))
for needle in ("gov.noaa.ncdc:C00837", "10.7289/V56W982J",
               "Pathfinder Atmospheres - Extended (PATMOS-x), Version 5.3",
               "Cite as: Andrew K. Heidinger"):
    if needle not in text:
        raise SystemExit(f"NCEI ISO record lacks {needle!r}")
blocks = re.findall(r"<gmd:(?:useConstraints|useLimitation|otherConstraints)>(.*?)</gmd:(?:useConstraints|useLimitation|otherConstraints)>", text)
if not blocks:
    raise SystemExit("NCEI ISO record has no use-constraint blocks")
plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", " | ".join(blocks))).strip()
for word in ("noncommercial", "non-commercial", "not be redistributed", "prohibited", "license agreement"):
    if word in plain.lower():
        raise SystemExit(f"NCEI use constraints now mention {word!r}: {plain[:400]}")
print("iso_record=ok constraints:", plain[:700])
PY

# 2. Granule byte ranges.
fetch_range() {  # $1 url, $2 etag, $3 start, $4 end (inclusive), $5 range dir
  local url="$1" etag="$2" a="$3" b="$4" rdir="$5"
  local len=$((b - a + 1)) out="$5/$3-$4.bin" code try
  for try in $(seq 1 "$MAX_TRIES"); do
    rm -f "$out.part"
    code="$(curl -sS --retry 5 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize $((len + 4096)) --user-agent "$UA" \
      -H "If-Range: \"$etag\"" -r "$a-$b" -o "$out.part" -w '%{http_code}' "$url")" || code="curl-error"
    if [ "$code" = "206" ] && [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" = "$len" ]; then
      mv "$out.part" "$out"
      return 0
    fi
    echo "range $a-$b of $(basename "$url"): http=$code size=$( [ -f "$out.part" ] && stat -c %s "$out.part" || echo 0) (try $try)"
    sleep 5
  done
  rm -f "$out.part"
  echo "FATAL: could not fetch range $a-$b of $url" >&2
  return 1
}

SUMMARY="$DOWNLOAD_DIR/granules.observed.tsv"
printf 'name\tstatus\tcheck\n' > "$SUMMARY.tmp"
n=0
while IFS=$'\t' read -r ymd name size etag _lm; do
  n=$((n + 1))
  url="$BASE/$name"
  rdir="$DOWNLOAD_DIR/$name.ranges"
  mkdir -p "$rdir"
  rm -f "$rdir"/*.part
  if line="$(python3 -I "$PY" check --sources "$SOURCES" --dir "$rdir" --name "$name" 2>/dev/null)"; then
    echo "[$n] present $line"
    printf '%s\tpresent\t%s\n' "$name" "$line" >> "$SUMMARY.tmp"
    continue
  fi
  head="$(curl -fsSIL --retry 5 --retry-delay 5 --retry-all-errors --max-time 60 \
    --user-agent "$UA" "$url" | tr -d '\r')"
  rsize="$(echo "$head" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  retag="$(echo "$head" | awk 'tolower($1)=="etag:"{v=$2} END{print v}' | tr -d '"')"
  if [ "$rsize" != "$size" ] || [ "$retag" != "$etag" ]; then
    echo "FATAL: $name upstream size/ETag $rsize/$retag != pinned $size/$etag (object changed upstream)" >&2
    exit 1
  fi
  done_planning=0
  for round in $(seq 1 "$MAX_ROUNDS"); do
    if ! plan_out="$(python3 -I "$PY" plan --sources "$SOURCES" --dir "$rdir" --name "$name")"; then
      echo "plan failed for $name (inconsistent local ranges?); discarding them and starting over"
      rm -rf "$rdir"
      mkdir -p "$rdir"
      continue
    fi
    if [ "$plan_out" = "complete" ]; then
      done_planning=1
      break
    fi
    while read -r word a b; do
      [ "$word" = "need" ] || { echo "FATAL: unexpected plan output: $word $a $b" >&2; exit 1; }
      fetch_range "$url" "$etag" "$a" "$b" "$rdir"
    done <<< "$plan_out"
  done
  if [ "$done_planning" != "1" ]; then
    echo "FATAL: $name still incomplete after $MAX_ROUNDS planning rounds" >&2
    exit 1
  fi
  if ! line="$(python3 -I "$PY" check --sources "$SOURCES" --dir "$rdir" --name "$name")"; then
    echo "FATAL: $name failed the content check; removing its ranges" >&2
    rm -rf "$rdir"
    exit 1
  fi
  echo "[$n] fetched $line"
  printf '%s\tfetched\t%s\n' "$name" "$line" >> "$SUMMARY.tmp"
done < <(tail -n +2 "$SOURCES")

mv "$SUMMARY.tmp" "$SUMMARY"
expected="$(tail -n +2 "$SOURCES" | grep -c .)"
got="$(tail -n +2 "$SUMMARY" | grep -c .)"
if [ "$got" != "$expected" ]; then
  echo "FATAL: expected $expected granules, checked $got" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID granules=$got bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
