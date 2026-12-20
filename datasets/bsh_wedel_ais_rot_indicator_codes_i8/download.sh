#!/usr/bin/env bash
# Download the 351 published 2025 day logs of the BSH ship-emission
# measurement station Wedel (Elbe) AIS receiver (2,283,492,653 bytes, sizes
# pinned in scripts/pinned_files.tsv from HEAD requests on 2026-12-20), plus
# the series Atom feed and the 12 monthly Atom feeds (license text and the
# authoritative day list; some days, e.g. 2025-03-15, were never published).
# Resumable: re-runs keep completed files and resume .part files.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="bsh_wedel_ais_rot_indicator_codes_i8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR/feeds" "$DL_DIR/logs"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

FEED_BASE="https://gdi.bsh.de/de/feed/AIS-data-for-ship-emission-measurement-on-the-mesurementsite-Wedel-2025"
DATA_BASE="https://gdi.bsh.de/de/data/AIS-data-for-ship-emission-measurement-on-the-mesurementsite-Wedel-2025"
PINNED="$SCRIPT_DIR/scripts/pinned_files.tsv"
CURL_SMALL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300)
CURL_BIG=(curl -fsSL -C - --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120)

# 1. Feeds (small; always refreshed). They carry the dl-de/by-2-0 <rights>
#    text and the list of published day logs.
"${CURL_SMALL[@]}" -o "$DL_DIR/feeds/series.xml" "$FEED_BASE-series.xml"
for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
  "${CURL_SMALL[@]}" -o "$DL_DIR/feeds/month_$m.xml" "$FEED_BASE-$m.xml"
done
grep -q 'Datenlizenz Deutschland' "$DL_DIR/feeds/series.xml" \
  || { echo "series feed no longer states the Datenlizenz Deutschland license"; exit 1; }

# 2. Day logs: the feed URL redirects (302) to the static file
#    data/OpenData/ShipEmissions/ship_emissions_Wedel_AIS_shipdata/..._YYYYMMDD.log,
#    which supports byte ranges. Exact-size pin; a changed size is refused
#    unless ALLOW_REISSUE=1 (BSH re-issued most 2025 files on 2026-01-22).
n=0; total=0
while IFS=$'\t' read -r day size lastmod static; do
  [[ "$day" == "day" || -z "$day" ]] && continue
  target="$DL_DIR/logs/wedel_$day.log"
  mm="${day:5:2}"; dd="${day:8:2}"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    :
  else
    rm -f "$target"
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    if [[ ! -f "$target.part" || "$(stat -c %s "$target.part")" != "$size" ]]; then
      "${CURL_BIG[@]}" -o "$target.part" "$DATA_BASE-${mm}_${dd}.log"
    fi
    got="$(stat -c %s "$target.part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch for $day: got $got, pinned $size (Last-Modified at pin: $lastmod)"
      if [[ "${ALLOW_REISSUE:-0}" != "1" ]]; then
        rm -f "$target.part"
        echo "Refusing (re-issued file?). Update scripts/pinned_files.tsv and the manifest, or rerun with ALLOW_REISSUE=1."
        exit 1
      fi
    fi
    mv "$target.part" "$target"
    echo "[$(date -Is)] fetched $day ($got bytes)"
  fi
  n=$((n + 1)); total=$((total + size))
done < "$PINNED"
echo "files_present=$n pinned_bytes=$total"
[[ "$n" == "351" ]] || { echo "expected 351 day logs, have $n"; exit 1; }

# 3. Semantic validation: feed license + day list equal the pins, every log
#    has its pinned size, real AIS position-report lines stamped with its own
#    day, ROT fields of the documented form; sha256 inventory.
python3 -I "$SCRIPT_DIR/scripts/validate_download.py" "$DL_DIR" "$PINNED"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
