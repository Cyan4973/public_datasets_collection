#!/usr/bin/env bash
# Fetch the CERN Open Data record 15009 metadata, the publisher's read_example.py
# schema file, and ONE pinned byte-range prefix (bytes 0..749,999,999) of the
# 9,574,309,832-byte z2e2j_zz4e_csv_data.tgz. The full archive is never fetched.
#
# Resumable: the prefix is appended to a .part file range by range. Each curl call
# requests bytes <have>-749999999; a stall (--speed-limit/--speed-time) ends the
# call, whatever arrived is kept after its Content-Range was checked, and the next
# attempt resumes. No --max-time on the big transfer.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cern_opendata_atlas_zee_lowlevel_channel_idx_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RECORD_URL="https://opendata.cern.ch/api/records/15009"
BASE_URL="https://opendata.cern.ch/eos/opendata/atlas/datascience/ATL-PHYS-PUB-2021-002"
TGZ_URL="$BASE_URL/z2e2j_zz4e_csv_data.tgz"
EXAMPLE_URL="$BASE_URL/read_example.py"
TOTAL_BYTES=9574309832
PREFIX_BYTES=750000000
PREFIX_FILE="$DOWNLOAD_DIR/z2e2j_zz4e_csv_data.prefix_0_749999999.tgz"
UA="openzl-public-datasets-atlas-zee-idx/1.0"
PY="python3 -I $RECIPE_DIR/scripts/atlas_zee_idx.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # small_get URL OUTPUT MAXBYTES
  local url="$1" output="$2" maxbytes="$3"
  if [ -s "$output" ]; then return; fi
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize "$maxbytes" --user-agent "$UA" \
    --output "$output.part" "$url"
  mv "$output.part" "$output"
}

small_get "$RECORD_URL" "$DOWNLOAD_DIR/record.json" 5000000
small_get "$EXAMPLE_URL" "$DOWNLOAD_DIR/read_example.py" 100000
$PY check-meta --record "$DOWNLOAD_DIR/record.json" --example "$DOWNLOAD_DIR/read_example.py"

if [ -s "$PREFIX_FILE" ] && [ "$(stat -c %s "$PREFIX_FILE")" = "$PREFIX_BYTES" ]; then
  echo "prefix already present: $PREFIX_FILE"
else
  part="$PREFIX_FILE.part"
  touch "$part"
  attempt=0
  while :; do
    have="$(stat -c %s "$part")"
    if [ "$have" -ge "$PREFIX_BYTES" ]; then break; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 60 ]; then
      echo "giving up after $((attempt - 1)) attempts at $have/$PREFIX_BYTES bytes" >&2
      exit 1
    fi
    echo "[$(date -Is)] attempt=$attempt range=$have-$((PREFIX_BYTES - 1))"
    rm -f "$part.chunk" "$part.hdr"
    set +e
    curl --fail --silent --show-error --location \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --range "$have-$((PREFIX_BYTES - 1))" \
      --dump-header "$part.hdr" --output "$part.chunk" "$TGZ_URL"
    status=$?
    set -e
    if [ -s "$part.chunk" ]; then
      # Accept the bytes only if the server answered 206 for exactly this range of
      # exactly this file (size and adler32-bearing ETag).
      python3 -I - "$part.hdr" "$have" "$((PREFIX_BYTES - 1))" "$TOTAL_BYTES" "$(stat -c %s "$part.chunk")" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="iso-8859-1").read()
start, end, total, got = map(int, sys.argv[2:])
blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
last = blocks[-1]
status = re.match(r"HTTP/\S+\s+(\d+)", last)
if not status or status.group(1) != "206":
    raise SystemExit(f"expected HTTP 206, got {last.splitlines()[0]!r}")
cr = re.findall(r"^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", last, re.I | re.M)
if not cr or tuple(map(int, cr[-1])) != (start, end, total):
    raise SystemExit(f"bad Content-Range {cr} for {start}-{end}/{total}")
etag = re.findall(r"^etag:\s*(.+?)\s*$", last, re.I | re.M)
if etag and "012176e0" not in etag[-1]:
    raise SystemExit(f"ETag {etag[-1]} no longer carries adler32 012176e0: upstream file changed")
if got > end - start + 1:
    raise SystemExit("server sent more bytes than requested")
PY
      cat "$part.chunk" >> "$part"
      echo "appended $(stat -c %s "$part.chunk") bytes (curl status $status); now $(stat -c %s "$part")/$PREFIX_BYTES"
    else
      echo "curl status $status, no bytes received"
    fi
    rm -f "$part.chunk" "$part.hdr"
    if [ "$(stat -c %s "$part")" -lt "$PREFIX_BYTES" ]; then sleep 5; fi
  done
  if [ "$(stat -c %s "$part")" != "$PREFIX_BYTES" ]; then
    echo "prefix size $(stat -c %s "$part") != $PREFIX_BYTES" >&2
    exit 1
  fi
  mv "$part" "$PREFIX_FILE"
fi

# Semantic check: exact size, gzip magic, pinned sha256 of the first 32 MB,
# first tar members parse and the first single-event CSV decodes.
$PY check-prefix --prefix "$PREFIX_FILE"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
