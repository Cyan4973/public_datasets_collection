#!/usr/bin/env bash
# Download the 46 complete single-file days of the 1998 World Cup web site
# access logs (Internet Traffic Archive, wc_dayX_1.gz for days 6-37, 42, 43,
# 81-92; 752,464,574 bytes) plus the dataset page used as license / format
# evidence. The HP WorldCup_tools archive is NOT downloaded. Network I/O is
# curl only; Python only inspects what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ita_worldcup98_http_response_size_bytes_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REFERENCE="$RECIPE_DIR/scripts/reference_checks.tsv"
BASE_URL="https://ita.ee.lbl.gov/traces/WorldCup"
PAGE_URL="https://ita.ee.lbl.gov/html/contrib/WorldCup.html"
UA="openzl-public-datasets-ita-worldcup98/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Dataset page: the data grant, the attribution, the struct layout and the
#    file-splitting rules must still be there.
page="$DOWNLOAD_DIR/WorldCup.html"
rm -f "$page.part"
curl --fail --silent --show-error --location --retry 6 --retry-delay 5 --retry-all-errors \
  --connect-timeout 30 --max-time 300 --max-filesize 1000000 --user-agent "$UA" \
  --output "$page.part" "$PAGE_URL"
mv "$page.part" "$page"
for needle in \
    "You have permission to use and redistribute these access logs freely" \
    "as long as this Copyright and Disclaimer is distributed unmodified" \
    "M. Arlitt and T. Jin" \
    "uint32_t size;" \
    "<em>size</em> - the number of bytes in the response" \
    "big endian = network order" \
    "In total there are 249 binary log files"; do
  grep -qF "$needle" "$page" || { echo "FATAL: dataset page lacks: $needle" >&2; exit 1; }
done
echo "page_validation=ok bytes=$(stat -c %s "$page")"

# Gzip ISIZE trailer (uncompressed length mod 2^32) must equal 20 * Total Requests.
isize_ok() {  # path total_requests
  local isize
  isize="$(tail -c 4 "$1" | od -An -tu4 --endian=little | tr -d ' ')"
  [[ "$isize" == "$(( ($2 * 20) % 4294967296 ))" ]]
}

file_ok() {  # path bytes total_requests
  [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]] && isize_ok "$1" "$3" && gzip -t "$1" 2>/dev/null
}

# 2. The 46 day files, pinned by Content-Length and the publisher's request count.
total=0
nfiles=0
: > "$DOWNLOAD_DIR/SHA256SUMS.observed.part"
while IFS=$'\t' read -r day file gz_bytes _lm total_requests _rest; do
  [[ "$day" =~ ^[0-9]+$ ]] || continue
  target="$DOWNLOAD_DIR/$file"
  if file_ok "$target" "$gz_bytes" "$total_requests"; then
    echo "cache_hit $file"
  else
    rm -f "$target"
    attempt=0
    while :; do
      have="$(stat -c %s "$target.part" 2>/dev/null || echo 0)"
      if (( have >= gz_bytes )); then
        if file_ok "$target.part" "$gz_bytes" "$total_requests"; then
          break
        fi
        echo "discarding full-size or oversized invalid $file.part ($have bytes)"
        rm -f "$target.part"
        have=0
      fi
      attempt=$((attempt + 1))
      if (( attempt > 20 )); then
        echo "FATAL: giving up on $file after 20 attempts" >&2
        exit 1
      fi
      echo "[$(date -Is)] fetch $file attempt=$attempt have=$have/$gz_bytes"
      curl --fail --silent --show-error --location \
        --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$target.part" "$BASE_URL/$file" </dev/null \
        || { echo "curl exit $? for $file; retrying"; sleep 10; }
    done
    mv "$target.part" "$target"
  fi
  file_ok "$target" "$gz_bytes" "$total_requests" \
    || { echo "FATAL: $file failed size / gzip -t / ISIZE check" >&2; exit 1; }
  (cd "$DOWNLOAD_DIR" && sha256sum "$file") >> "$DOWNLOAD_DIR/SHA256SUMS.observed.part"
  echo "file_validation=ok $file bytes=$gz_bytes requests=$total_requests"
  total=$((total + gz_bytes))
  nfiles=$((nfiles + 1))
done < "$REFERENCE"
mv "$DOWNLOAD_DIR/SHA256SUMS.observed.part" "$DOWNLOAD_DIR/SHA256SUMS.observed"

[[ "$nfiles" == 46 ]] || { echo "FATAL: expected 46 day files, got $nfiles" >&2; exit 1; }
[[ "$total" == 752464574 ]] || { echo "FATAL: expected 752464574 log bytes, got $total" >&2; exit 1; }

# 3. Semantic spot check on every file: the first 1,000 records decode as
#    timestamp-sorted requests inside that file's publisher time window.
python3 -I - "$DOWNLOAD_DIR" "$REFERENCE" <<'PY'
import gzip
import struct
import sys
from pathlib import Path

dl, ref = Path(sys.argv[1]), Path(sys.argv[2])
lines = [l for l in ref.read_text().splitlines() if l and not l.startswith("#")]
header = lines[0].split("\t")
for line in lines[1:]:
    row = dict(zip(header, line.split("\t")))
    with gzip.open(dl / row["file"], "rb") as handle:
        head = handle.read(20 * 1000)
    if len(head) != 20 * 1000:
        raise SystemExit(f"FATAL: {row['file']}: fewer than 1000 records")
    last = 0
    for t, _c, _o, size, _m, _s, _ty, _sv in struct.iter_unpack(">IIIIBBBB", head):
        if not int(row["min_time"]) <= t <= int(row["max_time"]) or t < last:
            raise SystemExit(f"FATAL: {row['file']}: timestamp {t} outside window or out of order")
        if size != 0xFFFFFFFF and size > int(row["max_size"]):
            raise SystemExit(f"FATAL: {row['file']}: size {size} above publisher max")
        last = t
print(f"record_spot_check=ok files={len(lines) - 1}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$nfiles log_bytes=$total dir_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
