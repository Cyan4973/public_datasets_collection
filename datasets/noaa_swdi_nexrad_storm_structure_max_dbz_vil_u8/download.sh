#!/usr/bin/env bash
# Fetch the NCEI SWDI nx3structure yearly CSV gzips for 2016, 2020 and 2023.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_swdi_nexrad_storm_structure_max_dbz_vil_u8"
BASE_URL="${SWDI_BASE_URL:-https://www.ncei.noaa.gov/pub/data/swdi/database-csv/v2}"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0 (noaa-swdi-nx3structure-u8)"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# year  expected_bytes  expected_sha256  "File written at" stamp in the gzip's second header line
# (pinned 2026-12-22 from HTTP HEAD and a range probe; Last-Modified
# 2017-01-15T09:51:15Z, 2021-01-15T10:36:39Z and 2024-01-15T14:41:37Z).
# 2024 is deliberately not used: its export does not list the cells of a
# volume scan in ascending MAX_REFLECT order like every other probed year.
# SHA-256 values were observed on the downloaded files (NCEI publishes none).
PINS="2016 780181608 594cfc27237eb0e1f2075472d9fdb63f31d3331951bd082f0561ab5c61fe4bef Sun Jan 15 02:50:00 EST 2017
2020 889868187 bd68914f8c69f87ac8401a10fcc9818f7a0cb690ba298d933e1b1864077d8ad3 Fri Jan 15 02:56:35 EST 2021
2023 896699497 3c013f9878b63a3a122365964f400bd6537255e6bd2d52053d348b179027aad3 Mon Jan 15 08:54:20 EST 2024"
HEADER_LINE="#ZTIME,LON,LAT,WSR_ID,CELL_ID,RANGE,AZIMUTH,BASE_HEIGHT,TOP_HEIGHT,VIL,MAX_REFLECT,HEIGHT"

# Remove the no-longer-used 2024 export from an earlier revision of this recipe
# so the candidate stays well under its byte cap.
for stale in structure-2024.csv.gz structure-2024.csv.gz.part; do
  if [ -e "$DOWNLOAD_DIR/$stale" ]; then
    echo "remove_stale path=$DOWNLOAD_DIR/$stale"
    rm -f "$DOWNLOAD_DIR/$stale"
  fi
done

INVENTORY="$DOWNLOAD_DIR/download_inventory.tsv"
printf 'year\turl\tbytes\tsha256\twritten_at\n' > "$INVENTORY.tmp"

while read -r year expected expected_sha written <&3; do
  name="structure-$year.csv.gz"
  url="$BASE_URL/$name"
  target="$DOWNLOAD_DIR/$name"
  if [ -s "$target" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit path=$target"
  else
    if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$target" "$target.part"; fi
    echo "fetch url=$url expected_bytes=$expected"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$target.part" "$url"
    mv "$target.part" "$target"
  fi
  actual="$(wc -c < "$target" | tr -d ' ')"
  if [ "$actual" != "$expected" ]; then
    echo "FATAL: $name size $actual != pinned $expected (upstream regenerated? re-pin after inspection)" >&2
    exit 1
  fi
  # Semantic checks: gzip magic, the experimental-data banner, the pinned
  # write stamp, the exact column header, and a well-formed first data row.
  python3 -I - "$target" "$year" "$written" "$HEADER_LINE" <<'PY'
import gzip, re, sys
path, year, written, header = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
with open(path, "rb") as fh:
    if fh.read(2) != b"\x1f\x8b":
        raise SystemExit(f"{path}: not a gzip payload")
with gzip.open(path, "rt", encoding="ascii", errors="replace") as fh:
    lines = [fh.readline().rstrip("\r\n") for _ in range(4)]
if not lines[0].startswith("#This file contains experimental data"):
    raise SystemExit(f"unexpected banner: {lines[0]!r}")
if lines[1] != f"#File written at {written}.":
    raise SystemExit(f"write stamp changed: {lines[1]!r} (expected {written!r})")
if lines[2] != header:
    raise SystemExit(f"unexpected column header: {lines[2]!r}")
row = lines[3].split(",")
if len(row) != 12 or not re.fullmatch(year + r"\d{10}", row[0]) or not row[9].isdigit() or not row[10].isdigit():
    raise SystemExit(f"malformed first data row: {lines[3]!r}")
print(f"header_ok year={year} first_row={lines[3]}")
PY
  echo "gzip_integrity_check path=$target"
  gzip -t "$target"
  sha="$(sha256sum "$target" | cut -d' ' -f1)"
  if [ "$sha" != "$expected_sha" ]; then
    echo "FATAL: $name sha256 $sha != pinned $expected_sha (upstream regenerated or corrupt; re-pin after inspection)" >&2
    exit 1
  fi
  echo "validated year=$year bytes=$actual sha256=$sha"
  printf '%s\t%s\t%s\t%s\t%s\n' "$year" "$url" "$actual" "$sha" "$written" >> "$INVENTORY.tmp"
done 3<<< "$PINS"

mv "$INVENTORY.tmp" "$INVENTORY"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
