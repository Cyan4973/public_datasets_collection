#!/usr/bin/env bash
# Fetch every UTC day file of the SMHI lightning archive (Blixtdata, UALF
# semicolon CSV) from START_DATE to END_DATE inclusive, i.e. the 256-ns
# nanosecond-lattice era of the TLP processor:
#   https://opendata-download-lightning.smhi.se/api/version/latest/year/<Y>.json
#   https://opendata-download-lightning.smhi.se/api/version/latest/year/<Y>/month/<M>.json
#   https://opendata-download-lightning.smhi.se/api/version/latest/year/<Y>/month/<M>/day/<D>/data.csv
# The day list is not hardcoded: the year and month JSON listings are walked
# and every calendar day in the range must be listed (the archive lists
# header-only days too). Every listed day is fetched (header-only and small
# days included) because the per-day stroke count is only known from the file;
# build.sh applies the >= 1000-stroke selection and lists the skipped days.
# Requests are sequential and spaced by SLEEP_BETWEEN seconds; curl retries
# with a stall bound (no hard --max-time on data files). Each file is
# validated (exact 25-column header, UALF version 0, integer time fields,
# row date == file date, no leap-second rows, final newline) before it is
# renamed into place. Re-runs skip files that already validate.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="smhi_lightning_archive_stroke_time_ns_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LISTING_DIR="$DOWNLOAD_DIR/listings"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/download_helper.py"
BASE="https://opendata-download-lightning.smhi.se/api/version/latest"
UA="openzl-public-datasets-smhi-lightning/1.0"
START_DATE="2021-03-01"
END_DATE="2026-11-30"
SLEEP_BETWEEN="${SLEEP_BETWEEN:-0.3}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LISTING_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID range=$START_DATE..$END_DATE"

fetch_small() {  # url out : small JSON listing, always refreshed
  local url="$1" out="$2"
  curl -fsSL --retry 8 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --max-time 120 -A "$UA" -o "$out.part" "$url"
  mv "$out.part" "$out"
  sleep "$SLEEP_BETWEEN"
}

# Liveness + top-level listing.
fetch_small "$BASE.json" "$LISTING_DIR/latest.json"
python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["key"]=="latest" and d["resource"], "bad latest.json"' "$LISTING_DIR/latest.json"
echo "liveness=ok"

DAYS_TXT="$DOWNLOAD_DIR/days.txt"
: > "$DAYS_TXT.tmp"
for year in $(seq "${START_DATE:0:4}" "${END_DATE:0:4}"); do
  fetch_small "$BASE/year/$year.json" "$LISTING_DIR/year_$year.json"
  for month in $(python3 -I "$HELPER" months "$LISTING_DIR/year_$year.json" "$year" "$START_DATE" "$END_DATE"); do
    fetch_small "$BASE/year/$year/month/$month.json" "$LISTING_DIR/month_${year}_$month.json"
    python3 -I "$HELPER" days "$LISTING_DIR/month_${year}_$month.json" "$year" "$month" "$START_DATE" "$END_DATE" >> "$DAYS_TXT.tmp"
  done
done
mv "$DAYS_TXT.tmp" "$DAYS_TXT"
ndays="$(wc -l < "$DAYS_TXT")"
expected_days=$(( ( $(date -u -d "$END_DATE" +%s) - $(date -u -d "$START_DATE" +%s) ) / 86400 + 1 ))
if [[ "$ndays" -ne "$expected_days" ]]; then
  echo "FATAL: listings gave $ndays days, expected $expected_days" >&2
  exit 1
fi
echo "listed_days=$ndays"

fetched=0
cached=0
while read -r date <&3; do
  y="${date:0:4}"; m="$((10#${date:5:2}))"; d="$((10#${date:8:2}))"
  mkdir -p "$DOWNLOAD_DIR/$y"
  target="$DOWNLOAD_DIR/$y/$date.csv"
  if [[ -f "$target" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    if python3 -I "$HELPER" validate "$date" "$target" >/dev/null; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached $target failed validation; refetching"
  fi
  url="$BASE/year/$y/month/$m/day/$d/data.csv"
  part="$target.part"
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    rm -f "$part"
    if curl -fsSL --compressed --retry 8 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --max-filesize 200000000 -A "$UA" -o "$part" "$url"; then
      if rows="$(python3 -I "$HELPER" validate "$date" "$part")"; then
        break
      fi
    fi
    if (( attempt >= 4 )); then
      echo "FATAL: $date failed after $attempt attempts ($url)" >&2
      rm -f "$part"
      exit 1
    fi
    sleep $((10 * attempt))
  done
  mv "$part" "$target"
  fetched=$((fetched + 1))
  echo "fetched $date rows=$rows bytes=$(stat -c %s "$target")"
  sleep "$SLEEP_BETWEEN"
done 3< "$DAYS_TXT"
echo "fetched=$fetched cached=$cached"

python3 -I "$HELPER" inventory "$DOWNLOAD_DIR" "$DAYS_TXT" > "$DOWNLOAD_DIR/download_inventory.tsv.tmp"
mv "$DOWNLOAD_DIR/download_inventory.tsv.tmp" "$DOWNLOAD_DIR/download_inventory.tsv"
python3 -I - "$DOWNLOAD_DIR/download_inventory.tsv" <<'EOF'
import sys
rows = [l.split("\t") for l in open(sys.argv[1]).read().splitlines()[1:]]
n = len(rows)
strokes = sum(int(r[1]) for r in rows)
size = sum(int(r[2]) for r in rows)
big = sum(1 for r in rows if int(r[1]) >= 1000)
empty = sum(1 for r in rows if int(r[1]) == 0)
print(f"inventory days={n} strokes={strokes} bytes={size} days_ge_1000={big} header_only={empty}")
if big < 20:
    sys.exit("FATAL: fewer than 20 days with >= 1000 strokes; archive content unexpected")
EOF
echo "[$(date -Is)] download done dataset=$DATASET_ID"
