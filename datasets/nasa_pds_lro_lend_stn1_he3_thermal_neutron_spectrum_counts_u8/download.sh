#!/usr/bin/env bash
# Download the 69 pinned LRO LEND science EDR day files (sources.tsv), their
# PDS3 labels and LEND_EDR_SCI.FMT from the NASA PDS Geosciences Node.
# Resumable (curl -C -, stall-based limits, no --max-time on big files), size
# and MD5 pinned per file (MD5s from the collection list lrolen_0xxx_261214.md5),
# and every .dat is checked for 86,400 rows with the 7C6EA12C sync before it
# is accepted.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lro_lend_stn1_he3_thermal_neutron_spectrum_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/lend_edr.py"
BASE="https://pds-geosciences.wustl.edu/lro/lro-l-lend-2-edr-v1/lrolen_0xxx"
FMT_BYTES=4261
FMT_SHA256="22a27f99d751cc8325c79e75dd1a4725b03a53754c7dfb19a8149efd4740632f"
DAT_BYTES=31968000
EXPECTED_DAYS=69
UA="openzl-public-datasets-lend-edr/1.0"
CURL_SMALL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --max-time 300 --user-agent "$UA")
CURL_BIG=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" self-test < /dev/null

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }
file_md5() { md5sum "$1" | cut -d' ' -f1; }

# Liveness and range support: one-byte range GET on the first pinned day.
read -r first_day first_dir < <(awk -F'\t' 'NR == 2 { print $1, $2 }' "$SOURCES")
live_headers="$DOWNLOAD_DIR/liveness.headers"
"${CURL_SMALL[@]}" --max-time 120 --range 0-0 --dump-header "$live_headers" --output /dev/null \
  "$BASE/data/$first_dir/lend_edr_sci_${first_day}.dat" < /dev/null
if ! grep -qiE "^content-range: bytes 0-0/${DAT_BYTES}[[:space:]]*$" "$live_headers"; then
  echo "FATAL: lend_edr_sci_${first_day}.dat size changed or byte ranges unsupported" >&2
  cat "$live_headers" >&2
  exit 1
fi
rm -f "$live_headers"
echo "liveness=ok first=lend_edr_sci_${first_day}.dat bytes=$DAT_BYTES"

# 1. Table structure file.
fmt="$DOWNLOAD_DIR/lend_edr_sci.fmt"
if [ "$(file_size "$fmt")" != "$FMT_BYTES" ] || [ "$(sha256sum "$fmt" | cut -d' ' -f1)" != "$FMT_SHA256" ]; then
  rm -f "$fmt.part"
  "${CURL_SMALL[@]}" --output "$fmt.part" "$BASE/label/lend_edr_sci.fmt" < /dev/null
  if [ "$(file_size "$fmt.part")" != "$FMT_BYTES" ] || [ "$(sha256sum "$fmt.part" | cut -d' ' -f1)" != "$FMT_SHA256" ]; then
    echo "FATAL: lend_edr_sci.fmt changed upstream (size/SHA-256 differ from the pin)" >&2
    exit 1
  fi
  mv "$fmt.part" "$fmt"
fi
python3 -I "$TOOL" check-fmt --fmt "$fmt" < /dev/null

# 2. Labels and day files.
total=$(($(wc -l < "$SOURCES") - 1))
n=0
while IFS=$'\t' read -r day rel_dir dat_bytes dat_md5 _rate _max _sclk lbl_md5; do
  [ "$day" = "day" ] && continue
  n=$((n + 1))
  case "$day" in 20[01][0-9][01][0-9][0-3][0-9]) ;; *) echo "FATAL: unexpected day $day" >&2; exit 1 ;; esac
  case "$rel_dir" in "${day:0:4}/${day}") ;; *) echo "FATAL: unexpected directory $rel_dir" >&2; exit 1 ;; esac
  [ "$dat_bytes" = "$DAT_BYTES" ] || { echo "FATAL: unexpected pinned size $dat_bytes for $day" >&2; exit 1; }
  dir="$DOWNLOAD_DIR/$rel_dir"
  mkdir -p "$dir"

  label="$dir/lend_edr_sci_${day}.lbl"
  if [ ! -f "$label" ] || [ "$(file_md5 "$label")" != "$lbl_md5" ]; then
    rm -f "$label.part"
    "${CURL_SMALL[@]}" --output "$label.part" "$BASE/data/$rel_dir/lend_edr_sci_${day}.lbl" < /dev/null
    if [ "$(file_md5 "$label.part")" != "$lbl_md5" ]; then
      echo "FATAL: lend_edr_sci_${day}.lbl MD5 differs from the pin" >&2
      exit 1
    fi
    mv "$label.part" "$label"
  fi
  python3 -I "$TOOL" check-label --label "$label" --day "$day" < /dev/null

  dat="$dir/lend_edr_sci_${day}.dat"
  if [ "$(file_size "$dat")" = "$dat_bytes" ] && [ "$(file_md5 "$dat")" = "$dat_md5" ]; then
    echo "have $n/$total $day bytes=$dat_bytes"
    continue
  fi
  rm -f "$dat"
  part="$dat.part"
  if [ "$(file_size "$part")" -gt "$dat_bytes" ]; then
    rm -f "$part"
  fi
  for attempt in 1 2 3 4 5 6 7 8; do
    [ "$(file_size "$part")" = "$dat_bytes" ] && break
    if "${CURL_BIG[@]}" --continue-at - --output "$part" "$BASE/data/$rel_dir/lend_edr_sci_${day}.dat" < /dev/null; then
      break
    fi
    echo "retry day=$day attempt=$attempt have=$(file_size "$part")/$dat_bytes" >&2
    if [ "$(file_size "$part")" -gt "$dat_bytes" ]; then
      rm -f "$part"
    fi
    sleep $((attempt * 15))
  done
  if [ "$(file_size "$part")" != "$dat_bytes" ]; then
    echo "FATAL: lend_edr_sci_${day}.dat is $(file_size "$part") bytes, expected $dat_bytes" >&2
    exit 1
  fi
  if [ "$(file_md5 "$part")" != "$dat_md5" ]; then
    echo "FATAL: lend_edr_sci_${day}.dat MD5 differs from the pin; removing the partial file" >&2
    rm -f "$part"
    exit 1
  fi
  if ! python3 -I "$TOOL" check-dat --dat "$part" < /dev/null; then
    echo "FATAL: lend_edr_sci_${day}.dat failed semantic validation; removing the file" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$dat"
  echo "fetched $n/$total $day bytes=$dat_bytes"
done < "$SOURCES"

if [ "$n" != "$EXPECTED_DAYS" ]; then
  echo "FATAL: expected $EXPECTED_DAYS pinned days, processed $n" >&2
  exit 1
fi

# 3. Prune day directories that are no longer pinned (e.g. 2010/20100115,
#    replaced by 20100116 in the repair phase), so the download directory
#    holds only the declared resources. Only YYYY/YYYYMMDD directories under
#    this dataset's download directory are considered.
for d in "$DOWNLOAD_DIR"/20[01][0-9]/20[01][0-9][01][0-9][0-3][0-9]; do
  [ -d "$d" ] || continue
  day="$(basename "$d")"
  if ! awk -F'\t' -v d="$day" 'NR > 1 && $1 == d { found = 1 } END { exit !found }' "$SOURCES"; then
    echo "prune unpinned day ${d#"$DOWNLOAD_DIR"/}"
    rm -f -- "$d/lend_edr_sci_${day}.dat" "$d/lend_edr_sci_${day}.dat.part" "$d/lend_edr_sci_${day}.lbl" \
      "$d/lend_edr_sci_${day}.lbl.part"
    rmdir -- "$d" 2>/dev/null || echo "note: $d not empty after prune, left in place"
  fi
done
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID days=$n"
