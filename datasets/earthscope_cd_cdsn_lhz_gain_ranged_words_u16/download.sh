#!/usr/bin/env bash
# Fetch the pinned CDSN station-day plan (plan.tsv) from the EarthScope FDSN
# dataselect service: one GET per station-day for CD.<sta>..LHZ (Streckeisen
# STS-1V long-period vertical, 1 sps, native CDSN gain-ranged 16-bit words,
# SEED data encoding 16). Also fetches the CD channel inventory (sensor
# epochs), the CD station-level StationXML (.UNRESTRICTED flags), the FDSN CD
# network page and the USGS data-licensing page (license basis).
#
# Access caveat: EarthScope announced that user authentication would be
# required for data downloads from 2026-12-15. Anonymous dataselect still
# answered on 2026-12-22, and this script uses anonymous access only; if
# EarthScope later enforces logins, it will fail (HTTP 401/403) instead of
# silently fetching something else.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="earthscope_cd_cdsn_lhz_gain_ranged_words_u16"
BASE="${EARTHSCOPE_FDSNWS_BASE:-https://service.earthscope.org/fdsnws}"
USGS_LICENSE_URL="https://www.usgs.gov/data-management/data-licensing"
NETWORK_URL="https://www.fdsn.org/networks/detail/CD/"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"
# www.usgs.gov (CloudFront) answers 403 to curl's default user agent; this
# compatible string is accepted.
UA_WEB="Mozilla/5.0 (compatible; openzl-public-datasets-collection/1.0)"
PACE_SECONDS="${PACE_SECONDS:-0.3}"

mkdir -p "$DOWNLOAD_DIR/mseed" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE"

fetch_small() {
  local url="$1" out="$2" ua="${3:-$UA}"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $out"; return 0
  fi
  curl --fail --silent --show-error --location --retry 8 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize 20000000 --user-agent "$ua" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

fetch_small "$BASE/station/1/query?net=CD&level=channel&format=text" "$DOWNLOAD_DIR/cd_channels.txt"
fetch_small "$BASE/station/1/query?net=CD&level=station&format=xml" "$DOWNLOAD_DIR/cd_stations.xml"
fetch_small "$NETWORK_URL" "$DOWNLOAD_DIR/fdsn_cd.html"
fetch_small "$USGS_LICENSE_URL" "$DOWNLOAD_DIR/usgs_data_licensing.html" "$UA_WEB"

n=0; fetched=0; cached=0; nodata=0
total="$(($(wc -l < "$RECIPE_DIR/plan.tsv") - 1))"
while IFS=$'\t' read -r sta day; do
  [ "$sta" = "station" ] && continue
  n=$((n + 1))
  case "$sta" in BJI|ENH|HIA|KMI|LSA|MDJ|QIZ|SSE|WMQ) ;; *) echo "FATAL: plan station $sta is not a kept CD STS-1V station" >&2; exit 1 ;; esac
  case "$day" in 198[6-9]-*|199[0-9]-*|200[01]-*) ;; *) echo "FATAL: plan day $day outside 1986-2001" >&2; exit 1 ;; esac
  next="$(date -u -d "$day + 1 day" +%F)"
  out="$DOWNLOAD_DIR/mseed/CD.$sta..LHZ.$day.mseed"
  if [ -e "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    cached=$((cached + 1)); continue
  fi
  url="$BASE/dataselect/1/query?net=CD&sta=$sta&loc=--&cha=LHZ&start=${day}T00:00:00&end=${next}T00:00:00&nodata=404"
  rm -f "$out.part"
  code="$(curl --silent --show-error --location --retry 8 --retry-delay 10 --retry-all-errors \
    --speed-limit 512 --speed-time 120 --max-filesize 20000000 \
    --user-agent "$UA" --output "$out.part" --write-out '%{http_code}' "$url" || true)"
  case "$code" in
    200)
      # semantic check: whole 4096-byte records and a miniSEED 2 fixed header
      # (6-char sequence number + D/R/Q/M quality + CD.<sta>..LHZ identity)
      sz="$(wc -c < "$out.part")"
      if [ "$sz" -lt 4096 ] || [ $((sz % 4096)) -ne 0 ]; then
        echo "FATAL: $sta $day: HTTP 200 but payload size $sz is not whole 4096-byte miniSEED records" >&2; exit 1
      fi
      if ! head -c 20 "$out.part" | LC_ALL=C grep -qaE "^[0-9 ]{6}[DRQM] $sta {4}LHZCD$"; then
        echo "FATAL: $sta $day: HTTP 200 but payload is not CD.$sta..LHZ miniSEED" >&2; exit 1
      fi ;;
    404|204) : > "$out.part"; nodata=$((nodata + 1)); echo "no_data $sta $day" ;;
    *) echo "FATAL: $sta $day: HTTP $code" >&2; rm -f "$out.part"; exit 1 ;;
  esac
  mv "$out.part" "$out"
  fetched=$((fetched + 1))
  if [ $((n % 50)) -eq 0 ]; then echo "progress $n/$total fetched=$fetched cached=$cached no_data=$nodata"; fi
  sleep "$PACE_SECONDS"
done < "$RECIPE_DIR/plan.tsv"
echo "station_days=$n fetched=$fetched cached=$cached no_data=$nodata"

# Full semantic validation: decoder self-test, then decode every record,
# confirm stream identity / encoding 16 / word order / record length / 1 sps /
# inventory epoch (and pinned_mseed.tsv sizes+sha256 when present), check the
# license pages, classify each station-day.
python3 -I "$RECIPE_DIR/scripts/selftest_mseed.py"
python3 -I "$RECIPE_DIR/scripts/cd.py" validate --recipe "$RECIPE_DIR" \
  --downloads "$DOWNLOAD_DIR" --outcome "$DOWNLOAD_DIR/download_outcome.tsv"
( cd "$DOWNLOAD_DIR" && find mseed -type f -name '*.mseed' | sort | xargs sha256sum > mseed.sha256 )
echo "bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
