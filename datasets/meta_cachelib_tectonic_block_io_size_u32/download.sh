#!/usr/bin/env bash
# Download 60 pinned 30-minute UTC clock-window byte ranges (twelve per day,
# starting every two hours at 00:00, 02:00, ..., 22:00 UTC on each of the
# 5 days) from the Meta CacheLib storage/202312 block-trace CSVs on
# the public S3 bucket cachelib-workload-sharing, plus license / schema
# evidence. Every range GET carries If-Match on the pinned S3 ETag, so a
# changed object fails with HTTP 412 instead of silently mixing versions.
# Network I/O is curl only; Python only inspects what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="meta_cachelib_tectonic_block_io_size_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
WIN_DIR="$DOWNLOAD_DIR/windows"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-cachelib-storage/1.0"
BUCKET="https://cachelib-workload-sharing.s3.amazonaws.com"
PREFIX="pub/storage/202312"
WINDOWS_TSV="$RECIPE_DIR/scripts/windows.tsv"
HEADER="op_time,block_id,block_id_size,io_size,io_offset,user_name,user_namespace,op_name,op_count,host_name,rs_shard_id"
MAX_DROP_FRACTION=0.0001

mkdir -p "$DOWNLOAD_DIR" "$WIN_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

declare -A SIZE=(
  [block_traces_1.csv]=1554951754 [block_traces_2.csv]=1582248138 [block_traces_3.csv]=1642608809
  [block_traces_4.csv]=1666220443 [block_traces_5.csv]=1709693765
)
declare -A ETAG=(
  [block_traces_1.csv]=cf230753267fef0da1e97ecec3969166-186 [block_traces_2.csv]=abfa35705081097a8242462005c24705-189
  [block_traces_3.csv]=4a1dd4f155fe0cc12bad9330272b9d98-196 [block_traces_4.csv]=13093a64b832fa1c42ad3fea9452bc95-199
  [block_traces_5.csv]=b80bc70b405adfbd2dec1e53300c143b-204
)

small_get() {  # url output [extra curl args...]
  local url="$1" out="$2"
  shift 2
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 6 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --max-time 300 --user-agent "$UA" "$@" --output "$out.part" "$url" || return 1
  [[ -s "$out.part" ]] || return 1
  mv "$out.part" "$out"
}

# 1. License evidence: CacheLib LICENSE (Apache-2.0) and the CacheBench doc
#    page stating the traces are licensed under the same license as CacheLib.
small_get "https://raw.githubusercontent.com/facebook/CacheLib/main/LICENSE" "$DOWNLOAD_DIR/LICENSE" --max-filesize 100000
grep -q "Apache License" "$DOWNLOAD_DIR/LICENSE" && grep -q "Version 2.0, January 2004" "$DOWNLOAD_DIR/LICENSE" \
  || { echo "FATAL: CacheLib LICENSE is no longer Apache-2.0" >&2; exit 1; }
echo "license_validation=ok Apache-2.0 bytes=$(stat -c %s "$DOWNLOAD_DIR/LICENSE")"
DOC="$DOWNLOAD_DIR/Cachebench_FB_HW_eval.md"
small_get "https://raw.githubusercontent.com/facebook/CacheLib/main/website/docs/Cache_Library_User_Guides/Cachebench_FB_HW_eval.md" "$DOC" --max-filesize 200000
for needle in \
    "These traces are licensed under the same license as CacheLib." \
    "storage/202312" \
    "5 consecutive days from a Meta's block storage cluster consisting of 3000 hosts at the sampling ratio of 1/4000"; do
  grep -qF "$needle" "$DOC" || { echo "FATAL: CacheBench doc lacks: $needle" >&2; exit 1; }
done
echo "doc_validation=ok bytes=$(stat -c %s "$DOC")"

# 2. Bucket listing: the five trace objects must still have the pinned
#    sizes and ETags; config_storage.json is fetched and MD5-checked (its ETag
#    is a single-part MD5).
LISTING="$DOWNLOAD_DIR/listing_pub_storage.xml"
small_get "$BUCKET/?list-type=2&prefix=pub/storage/" "$LISTING" --max-filesize 1000000
python3 -I - "$LISTING" <<'PY'
import sys
import xml.etree.ElementTree as ET

PINS = {
    "pub/storage/202312/block_traces_1.csv": (1554951754, "cf230753267fef0da1e97ecec3969166-186"),
    "pub/storage/202312/block_traces_2.csv": (1582248138, "abfa35705081097a8242462005c24705-189"),
    "pub/storage/202312/block_traces_3.csv": (1642608809, "4a1dd4f155fe0cc12bad9330272b9d98-196"),
    "pub/storage/202312/block_traces_4.csv": (1666220443, "13093a64b832fa1c42ad3fea9452bc95-199"),
    "pub/storage/202312/block_traces_5.csv": (1709693765, "b80bc70b405adfbd2dec1e53300c143b-204"),
    "pub/storage/202312/config_storage.json": (1338, "13ef93a9504fecb9e40b1887228da994"),
}
ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
root = ET.parse(sys.argv[1]).getroot()
seen = {}
for c in root.findall("s:Contents", ns):
    seen[c.findtext("s:Key", namespaces=ns)] = (int(c.findtext("s:Size", namespaces=ns)), c.findtext("s:ETag", namespaces=ns).strip('"'))
for key, pin in PINS.items():
    if seen.get(key) != pin:
        raise SystemExit(f"FATAL: listing mismatch for {key}: {seen.get(key)} != {pin}")
print(f"listing_validation=ok objects={len(seen)}")
PY
CONFIG="$DOWNLOAD_DIR/config_storage.json"
small_get "$BUCKET/$PREFIX/config_storage.json" "$CONFIG" --max-filesize 100000
[[ "$(md5sum "$CONFIG" | cut -d' ' -f1)" == 13ef93a9504fecb9e40b1887228da994 ]] \
  || { echo "FATAL: config_storage.json md5 mismatch" >&2; exit 1; }
grep -q '"block-replay"' "$CONFIG" || { echo "FATAL: config_storage.json is not a block-replay config" >&2; exit 1; }
echo "config_validation=ok"

# 3. Exact CSV header of every daily file (first 4 KiB, If-Match pinned).
for name in "${!SIZE[@]}"; do
  head_file="$DOWNLOAD_DIR/head_${name%.csv}.csv"
  small_get "$BUCKET/$PREFIX/$name" "$head_file" -r 0-4095 -H "If-Match: \"${ETAG[$name]}\"" --max-filesize 100000
  [[ "$(stat -c %s "$head_file")" == 4096 ]] || { echo "FATAL: $name head range is not 4096 bytes" >&2; exit 1; }
  [[ "$(head -n 1 "$head_file" | tr -d '\r')" == "$HEADER" ]] || { echo "FATAL: unexpected CSV header in $name" >&2; exit 1; }
done
echo "header_validation=ok files=${#SIZE[@]}"

# 4. Windows: bytes [start-512, end+11) of each pinned window, resumable
#    by appending further range GETs to a .part file (curl --continue-at does
#    not combine with --range). Stall detection, no hard time limit.
fetch_range() {  # name first_byte last_byte_inclusive out
  local name="$1" a="$2" b="$3" out="$4"
  local url="$BUCKET/$PREFIX/$name" expected=$(( b - a + 1 )) attempt=0 have code
  while :; do
    have=$(stat -c %s "$out.part" 2>/dev/null || echo 0)
    if (( have == expected )); then break; fi
    if (( have > expected )); then echo "discarding oversized $out.part"; rm -f "$out.part"; continue; fi
    attempt=$((attempt + 1))
    if (( attempt > 30 )); then echo "FATAL: giving up on $out after 30 attempts" >&2; return 1; fi
    rm -f "$out.chunk"
    code=$(curl --silent --show-error --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" -H "If-Match: \"${ETAG[$name]}\"" -r "$(( a + have ))-$b" \
      --write-out '%{http_code}' --output "$out.chunk" "$url") || true
    if [[ "$code" == 412 ]]; then echo "FATAL: $name changed upstream (If-Match ETag failed)" >&2; return 1; fi
    if [[ "$code" == 206 ]]; then
      [[ -f "$out.chunk" ]] && cat "$out.chunk" >> "$out.part"
    else
      echo "range GET http=$code for $out (attempt $attempt); retrying"
      sleep 10
    fi
    rm -f "$out.chunk"
  done
  mv "$out.part" "$out"
}

n=0
total=0
while IFS=$'\t' read -r name label t_start t_end start end etag; do
  [[ "$name" == file ]] && continue
  [[ "$etag" == "${ETAG[$name]}" ]] || { echo "FATAL: windows.tsv etag mismatch for $name" >&2; exit 1; }
  (( start >= 512 && end + 11 <= ${SIZE[$name]} && end > start )) || { echo "FATAL: bad range $name $label" >&2; exit 1; }
  day=$(date -u -d "@$t_start" +%Y%m%d)
  out="$WIN_DIR/${name%.csv}_${day}T${label}Z.csvwin"
  if [[ -f "$out" ]] && python3 -I "$RECIPE_DIR/scripts/check_window.py" "$out" "$t_start" "$t_end" "$start" "$end" "$MAX_DROP_FRACTION" >/dev/null 2>&1; then
    echo "cache_hit $(basename "$out")"
  else
    rm -f "$out"
    echo "[$(date -Is)] fetch $(basename "$out") bytes=$(( end - start + 523 ))"
    fetch_range "$name" $(( start - 512 )) $(( end + 10 )) "$out"
    if ! python3 -I "$RECIPE_DIR/scripts/check_window.py" "$out" "$t_start" "$t_end" "$start" "$end" "$MAX_DROP_FRACTION"; then
      mv "$out" "$out.rejected"
      echo "FATAL: window failed semantic check: $out" >&2
      exit 1
    fi
  fi
  n=$((n + 1))
  total=$(( total + end - start + 523 ))
done < "$WINDOWS_TSV"
(( n == 60 )) || { echo "FATAL: expected 60 windows, got $n" >&2; exit 1; }
echo "windows_ok count=$n bytes=$total"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
