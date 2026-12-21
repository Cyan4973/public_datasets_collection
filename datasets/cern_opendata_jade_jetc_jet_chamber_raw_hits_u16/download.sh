#!/usr/bin/env bash
# Download eight pinned JADE 1986 raw tape files (CERN Open Data record 26999, CC0-1.0).
# Resumable curl (-C -) with stall detection; adler32 + size + FPACK/JETC-format validation.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cern_opendata_jade_jetc_jet_chamber_raw_hits_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RECORD_URL="https://opendata.cern.ch/api/records/26999"
BASE_URL="https://opendata.cern.ch/eos/opendata/jade/datasets/jadetapes"
UA="openzl-public-datasets-jade-jetc/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1) Record metadata: license, identity, and the pinned file sizes/checksums.
record="$DOWNLOAD_DIR/record_26999.json"
if [ ! -s "$record" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize 50000000 --user-agent "$UA" \
    --header "Accept: application/json" --output "$record.part" "$RECORD_URL"
  mv "$record.part" "$record"
fi
python3 -I - "$record" "$RECIPE_DIR/selection.tsv" <<'PY'
import json, sys
rec = json.load(open(sys.argv[1], encoding="utf-8"))
md = rec.get("metadata") or {}
if int(md.get("recid") or rec.get("id") or 0) != 26999:
    raise SystemExit(f"unexpected record id {md.get('recid')!r}")
lic = (md.get("license") or {}).get("attribution")
if lic != "CC0-1.0":
    raise SystemExit(f"record license changed: {lic!r}")
title = md.get("title", "")
if "JADE" not in title:
    raise SystemExit(f"record title does not identify JADE: {title!r}")
files = {}
for idx in md.get("_file_indices", []):
    for f in idx.get("files", []):
        uri = f.get("uri", "")
        if "jadetapes/" in uri:
            files[uri.split("jadetapes/", 1)[1]] = f
n = 0
for line in open(sys.argv[2], encoding="utf-8"):
    if not line.strip() or line.startswith("#"):
        continue
    block, tape, fname, size, adler, file_id = line.rstrip("\n").split("\t")
    f = files.get(f"{tape}/{fname}")
    if f is None:
        raise SystemExit(f"{tape}/{fname} not listed in record 26999")
    if int(f["size"]) != int(size) or f.get("checksum") != f"adler32:{adler}" or f.get("file_id") != file_id:
        raise SystemExit(f"{tape}/{fname}: record metadata changed: {f.get('size')} {f.get('checksum')} {f.get('file_id')}")
    n += 1
print(f"metadata_validation=ok record=26999 license=CC0-1.0 pinned_files={n}")
PY

validate_file() {
  # args: path size adler32 ; checks size, adler32, FPACK record layout and raw JETC format 102
  python3 -I - "$1" "$2" "$3" <<'PY'
import struct, sys, zlib
path, size, adler = sys.argv[1], int(sys.argv[2]), sys.argv[3]
import os
actual = os.path.getsize(path)
if actual != size:
    raise SystemExit(f"size mismatch {path}: {actual} != {size}")
a = 1
with open(path, "rb") as fh:
    while chunk := fh.read(1 << 24):
        a = zlib.adler32(chunk, a)
if f"{a & 0xFFFFFFFF:08x}" != adler:
    raise SystemExit(f"adler32 mismatch {path}: {a & 0xFFFFFFFF:08x} != {adler}")
# semantic check: first 20 physical records are FPACK with JETC format code 102
NW = 6930
if size % (NW * 4):
    raise SystemExit("size is not a whole number of 6930-word physical records")
jetc = 0
with open(path, "rb") as fh:
    for _ in range(20):
        buf = fh.read(NW * 4)
        w = struct.unpack(f">{NW}I", buf)
        if w[0] != NW or w[2] != 0x04030201:
            raise SystemExit("not an FPACK physical record")
        i = 2
        while i < w[1]:
            if w[i] != 0x04030201:
                raise SystemExit("bad FPACK segment header")
            j, end = i + 11, i + 11 + w[i + 10]
            while j < end:
                if w[j + 1] == 0x4A455443 and w[j + 7] == 0:  # 'JETC', first piece
                    if w[j + 3] != 0 or (w[j + 10] >> 16) != 102:
                        raise SystemExit(f"JETC bank NR={w[j+3]} format={w[j+10]>>16}, expected NR 0 / 102")
                    jetc += 1
                j += 10 + w[j + 8]
            i = end
if jetc == 0:
    raise SystemExit("no JETC banks in the first 20 physical records")
print(f"file_validation=ok {os.path.basename(os.path.dirname(path))}/{os.path.basename(path)} bytes={size} adler32={adler} jetc_banks_checked={jetc}")
PY
}

total=0
while IFS=$'\t' read -r block tape fname size adler file_id; do
  case "$block" in ''|'#'*) continue ;; esac
  out_dir="$DOWNLOAD_DIR/$tape"
  out="$out_dir/$fname"
  mkdir -p "$out_dir"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if validate_file "$out" "$size" "$adler"; then
      echo "cache_hit $tape/$fname"
      total=$((total + size))
      continue
    fi
    echo "cached file invalid; re-downloading $tape/$fname"
    rm -f "$out"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$out.part"
  if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
    rm -f "$out.part"
  fi
  echo "[$(date -Is)] fetching $tape/$fname ($size bytes)"
  attempt=0
  until [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -eq "$size" ] || curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$BASE_URL/$tape/$fname"; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 5 ]; then
      echo "FATAL: download failed repeatedly for $tape/$fname" >&2
      exit 1
    fi
    echo "curl interrupted (attempt $attempt); resuming in 15 s"
    sleep 15
  done
  if ! validate_file "$out.part" "$size" "$adler"; then
    echo "FATAL: validation failed for $tape/$fname; removing partial payload" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  total=$((total + size))
done < "$RECIPE_DIR/selection.tsv"

echo "downloaded_bytes_total=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
