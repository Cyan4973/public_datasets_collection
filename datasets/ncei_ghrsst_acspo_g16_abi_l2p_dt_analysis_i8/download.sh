#!/usr/bin/env bash
# Download the pinned NOAA/STAR ACSPO v2.70 GOES-16 ABI L2P hourly granules
# (21:00 UTC, 1st/15th of each month of 2024, see sources.tsv) from NOAA NCEI
# (anonymous HTTPS, Apache static files with Range support), plus the NCEI
# ISO metadata record as license/provenance evidence.
#
# Per granule:
#   1. HEAD (-L): Content-Length must equal the pin.  If the ETag differs from
#      the pin, any partial .part file is discarded before resuming (the object
#      may have been replaced); the content checks below stay authoritative.
#   2. curl -C - into <name>.part with stall-based limits (no --max-time).
#   3. Accept only if the size matches, the SHA-256 matches the pin (when
#      pinned), and scripts/acspo_dt.py check-file passes: HDF5 parse with
#      checksummed metadata, global attributes (id ABI_G16-STAR-L2P-v2.7,
#      platform GOES-16, product_version 2.70, GOES-East SSP longitude, start
#      time inside the granule hour), time variable inside the hour, and
#      dt_analysis int8 (1,5424,5424), 4 chunks of 2712x2712, shuffle(1) +
#      deflate, scale 0.1, offset 0, fill -128, valid -127..127, full decode
#      and degeneracy profile.
#   Then rename to <name>.  Observed SHA-256 digests go to sha256.observed.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ncei_ghrsst_acspo_g16_abi_l2p_dt_analysis_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://www.ncei.noaa.gov/data/oceans/ghrsst/L2P/GOES16/STAR/2024"
ISO_URL="https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.nodc:GHRSST-ABI_G16-STAR-L2P/xml"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/acspo_dt.py"
MAX_TRIES=5
UA="openzl-public-datasets-ghrsst-acspo/1.0"

mkdir -p "$DOWNLOAD_DIR/docs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$PY" selftest

# 1. License / provenance evidence: the NCEI ISO 19115 record of the collection.
iso="$DOWNLOAD_DIR/docs/ncei_iso_GHRSST-ABI_G16-STAR-L2P.xml"
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 --max-filesize 20000000 \
  --user-agent "$UA" -o "$iso.part" "$ISO_URL"
mv "$iso.part" "$iso"
python3 -I - "$iso" <<'PY'
import re
import sys
from pathlib import Path

text = re.sub(r"\s+", " ", Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace"))
for needle in ("gov.noaa.nodc:GHRSST-ABI_G16-STAR-L2P", "10.25921/ayf6-c438",
               "GHRSST NOAA/STAR GOES-16 ABI L2P America Region SST v2.70",
               "accessLevel: public", "Cite as: Ignatov, Alexander"):
    if needle not in text:
        raise SystemExit(f"NCEI ISO record lacks {needle!r}")
blocks = re.findall(r"<gmd:(?:useConstraints|useLimitation)>(.*?)</gmd:(?:useConstraints|useLimitation)>", text)
if not blocks:
    raise SystemExit("NCEI ISO record has no useConstraints/useLimitation block")
plain = re.sub(r"<[^>]+>", " ", " | ".join(blocks))
plain = re.sub(r"\s+", " ", plain).strip()
for word in ("noncommercial", "non-commercial", "not be redistributed", "prohibited", "license agreement"):
    if word in plain.lower():
        raise SystemExit(f"NCEI useConstraints now mention {word!r}: {plain[:400]}")
print("iso_record=ok constraints:", plain[:900])
PY

# 2. Granules.
OBSERVED="$DOWNLOAD_DIR/sha256.observed.tsv"
: > "$OBSERVED.tmp"

record_ok() {  # $1 = present|fetched, $2 = check-file output line "ok <name> sha256=<hex> ..."
  echo "$1 $2"
  local name sha
  name="$(echo "$2" | awk '{print $2}')"
  sha="$(echo "$2" | sed -n 's/.*sha256=\([0-9a-f]\{64\}\).*/\1/p')"
  printf '%s\t%s\n' "$name" "$sha" >> "$OBSERVED.tmp"
}

while IFS=$'\t' read -r doy _date name size etag _lm _fill _sha; do
  out="$DOWNLOAD_DIR/$name"
  url="$BASE/$doy/$name"
  if [ -f "$out" ]; then
    if line="$(python3 -I "$PY" check-file --sources "$SOURCES" --file "$out" --name "$name")"; then
      record_ok present "$line"
      continue
    fi
    echo "discarding invalid local copy of $name"
    rm -f "$out"
  fi
  ok=0
  for try in $(seq 1 "$MAX_TRIES"); do
    head="$(curl -fsSIL --retry 5 --retry-delay 5 --retry-all-errors --max-time 60 \
      --user-agent "$UA" "$url" | tr -d '\r')" || { echo "HEAD failed for $name"; sleep 15; continue; }
    rsize="$(echo "$head" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
    retag="$(echo "$head" | awk 'tolower($1)=="etag:"{v=$2} END{print v}' | tr -d '"')"
    if [ "$rsize" != "$size" ]; then
      echo "FATAL: $name upstream Content-Length $rsize != pinned $size (object changed upstream)" >&2
      exit 1
    fi
    if [ "$retag" != "$etag" ]; then
      echo "WARNING: $name ETag $retag != pinned $etag; restarting from zero"
      rm -f "$out.part"
    fi
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
      rm -f "$out.part"
    fi
    have="$( [ -f "$out.part" ] && stat -c %s "$out.part" || echo 0)"
    echo "[$(date -Is)] fetch $name try=$try size=$size have=$have"
    if [ "$have" != "$size" ]; then
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --silent --show-error --user-agent "$UA" --output "$out.part" "$url" || {
          echo "curl failed for $name (try $try); will resume"; sleep 10; continue; }
    fi
    if [ "$(stat -c %s "$out.part")" != "$size" ]; then
      echo "size mismatch after transfer for $name; resuming"
      continue
    fi
    if line="$(python3 -I "$PY" check-file --sources "$SOURCES" --file "$out.part" --name "$name")"; then
      mv "$out.part" "$out"
      record_ok fetched "$line"
      ok=1
      break
    fi
    echo "content validation failed for $name; discarding and refetching"
    rm -f "$out.part"
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid copy of $name after $MAX_TRIES tries" >&2
    exit 1
  fi
done < <(tail -n +2 "$SOURCES")

mv "$OBSERVED.tmp" "$OBSERVED"
count="$(find "$DOWNLOAD_DIR" -maxdepth 1 -name '*.nc' | wc -l)"
expected="$(tail -n +2 "$SOURCES" | grep -c .)"
if [ "$count" != "$expected" ]; then
  echo "FATAL: expected $expected granules, found $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
