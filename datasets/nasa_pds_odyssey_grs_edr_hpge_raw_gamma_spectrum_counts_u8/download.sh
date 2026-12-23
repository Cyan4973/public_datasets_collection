#!/usr/bin/env bash
# Download the pinned Odyssey GRS EDR gamma_spectra row windows (sources.tsv),
# their PDS3 labels and GAMMA_SPECTRA_COLS.FMT from the NASA PDS Geosciences
# Node (ody-m-grs-2-edr-v1/odge1_xxxx).
#
# For each pinned day only one contiguous window of whole 33,075-byte rows is
# fetched with an HTTP byte range (the daily .dat files are ~140 MB; the
# window is 128 rows = 4,233,600 bytes). Every response must be HTTP 206 with
# the exact Content-Range "bytes a-b/<FILE_RECORDS*33075>", the exact length,
# and every row's UTC must lie on the pinned day and increase monotonically.
# Labels are size+SHA-256 pinned, the FMT is SHA-256 pinned. The 73 MB volume
# MD5 list is NOT fetched (windows are partial files; it cannot check them).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_odyssey_grs_edr_hpge_raw_gamma_spectrum_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/grs_edr.py"
BASE="https://pds-geosciences.wustl.edu/ody/ody-m-grs-2-edr-v1/odge1_xxxx"
ROW=33075
FMT_BYTES=10071
FMT_SHA256="2b092a0963bdf3114a579e43fc1e81009f1b5a78c4b22321084d45bc395bbf34"
UA="openzl-public-datasets-odyssey-grs-edr/1.0"
CURL_SMALL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --max-time 300 --user-agent "$UA")
CURL_RANGE=(curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" self-test < /dev/null

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }
file_sha() { sha256sum "$1" | cut -d' ' -f1; }

EXPECTED_DAYS=$(($(wc -l < "$SOURCES") - 1))
[ "$EXPECTED_DAYS" -gt 0 ] || { echo "FATAL: empty sources.tsv" >&2; exit 1; }

# Liveness and byte-range support: one-byte range GET on the first pinned day.
read -r first_day first_year first_bytes < <(awk -F'\t' 'NR == 2 { print $1, $2, $4 }' "$SOURCES")
live_headers="$DOWNLOAD_DIR/liveness.headers"
"${CURL_SMALL[@]}" --max-time 120 --range 0-0 --dump-header "$live_headers" --output /dev/null \
  "$BASE/$first_year/$first_day/gamma_spectra_${first_day}.dat" < /dev/null
if ! grep -qiE "^content-range: bytes 0-0/${first_bytes}[[:space:]]*$" "$live_headers"; then
  echo "FATAL: gamma_spectra_${first_day}.dat size changed or byte ranges unsupported" >&2
  cat "$live_headers" >&2
  exit 1
fi
rm -f "$live_headers"
echo "liveness=ok first=gamma_spectra_${first_day}.dat bytes=$first_bytes"

# 1. Column structure file.
fmt="$DOWNLOAD_DIR/gamma_spectra_cols.fmt"
if [ "$(file_size "$fmt")" != "$FMT_BYTES" ] || [ "$(file_sha "$fmt")" != "$FMT_SHA256" ]; then
  rm -f "$fmt.part"
  "${CURL_SMALL[@]}" --output "$fmt.part" "$BASE/label/gamma_spectra_cols.fmt" < /dev/null
  if [ "$(file_size "$fmt.part")" != "$FMT_BYTES" ] || [ "$(file_sha "$fmt.part")" != "$FMT_SHA256" ]; then
    echo "FATAL: gamma_spectra_cols.fmt changed upstream (size/SHA-256 differ from the pin)" >&2
    exit 1
  fi
  mv "$fmt.part" "$fmt"
fi
python3 -I "$TOOL" check-fmt --fmt "$fmt" < /dev/null

# 2. Labels and row windows.
n=0
while IFS=$'\t' read -r day year file_records dat_bytes start_row window_rows lbl_bytes lbl_sha _u1 _u2 _tries; do
  [ "$day" = "day" ] && continue
  n=$((n + 1))
  case "$day" in 200[2-9][01][0-9][0-3][0-9]) ;; *) echo "FATAL: unexpected day $day" >&2; exit 1 ;; esac
  [ "$year" = "${day:0:4}" ] || { echo "FATAL: year $year does not match day $day" >&2; exit 1; }
  [ "$dat_bytes" = "$((file_records * ROW))" ] || { echo "FATAL: pinned size mismatch for $day" >&2; exit 1; }
  dir="$DOWNLOAD_DIR/$year/$day"
  mkdir -p "$dir"

  label="$dir/gamma_spectra_${day}.lbl"
  if [ "$(file_size "$label")" != "$lbl_bytes" ] || [ "$(file_sha "$label")" != "$lbl_sha" ]; then
    rm -f "$label.part"
    "${CURL_SMALL[@]}" --output "$label.part" "$BASE/$year/$day/gamma_spectra_${day}.lbl" < /dev/null
    if [ "$(file_size "$label.part")" != "$lbl_bytes" ] || [ "$(file_sha "$label.part")" != "$lbl_sha" ]; then
      echo "FATAL: gamma_spectra_${day}.lbl differs from the pin (size/SHA-256)" >&2
      exit 1
    fi
    mv "$label.part" "$label"
  fi
  python3 -I "$TOOL" check-label --label "$label" --day "$day" --file-records "$file_records" < /dev/null

  win_bytes=$((window_rows * ROW))
  first=$((start_row * ROW))
  last=$((first + win_bytes - 1))
  win="$dir/$(printf 'gamma_spectra_%s.rows_%06d_%04d.bin' "$day" "$start_row" "$window_rows")"
  if [ "$(file_size "$win")" = "$win_bytes" ]; then
    echo "have $n/$EXPECTED_DAYS $day rows=$start_row+$window_rows"
    continue
  fi
  part="$win.part"
  hdrs="$win.headers"
  ok=0
  for attempt in 1 2 3 4 5 6; do
    rm -f "$part" "$hdrs"
    code=$("${CURL_RANGE[@]}" --max-filesize "$((win_bytes + 4096))" --range "$first-$last" --dump-header "$hdrs" --output "$part" \
      --write-out '%{http_code}' "$BASE/$year/$day/gamma_spectra_${day}.dat" < /dev/null) || code="curl_error"
    if [ "$code" = "206" ] && [ "$(file_size "$part")" = "$win_bytes" ] \
      && grep -qiE "^content-range: bytes ${first}-${last}/${dat_bytes}[[:space:]]*$" "$hdrs"; then
      ok=1
      break
    fi
    echo "retry day=$day attempt=$attempt http=$code have=$(file_size "$part")/$win_bytes" >&2
    sleep $((attempt * 10))
  done
  if [ "$ok" != 1 ]; then
    echo "FATAL: range $first-$last of gamma_spectra_${day}.dat did not return HTTP 206 with the exact content-range/length" >&2
    [ -f "$hdrs" ] && cat "$hdrs" >&2
    rm -f "$part" "$hdrs"
    exit 1
  fi
  if ! python3 -I "$TOOL" check-window --window "$part" --day "$day" --rows "$window_rows" < /dev/null; then
    echo "FATAL: window of gamma_spectra_${day}.dat failed semantic validation; removing it" >&2
    rm -f "$part" "$hdrs"
    exit 1
  fi
  rm -f "$hdrs"
  mv "$part" "$win"
  echo "fetched $n/$EXPECTED_DAYS $day rows=$start_row+$window_rows bytes=$win_bytes"
done < "$SOURCES"

if [ "$n" != "$EXPECTED_DAYS" ]; then
  echo "FATAL: expected $EXPECTED_DAYS pinned days, processed $n" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID days=$n"
