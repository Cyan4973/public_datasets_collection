#!/usr/bin/env bash
# Fetch a pinned leading byte range (bytes 0..209715199, 200 MiB) of the single
# 150.4 GB zstd-compressed Alibaba EBS 2020 io_traces CSV from the public
# cacheMon S3 mirror, plus the two README files that carry the CC BY 4.0 grant
# and the column schema. Nothing else is downloaded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="alibaba_ebs2020_block_io_offsets_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets/1.0 (numeric dataset collection)"
OBJECT_URL="https://cache-datasets.s3.amazonaws.com/cache_dataset_txt/2020_alibabaBlock/alibabaBlock2020.csv.zst"
OBJECT_SIZE=150421221737
OBJECT_ETAG='"f3e7bc83ebc8577e8deb21fb998cfb80-8966"'
PREFIX_BYTES=209715200
HEAD_BYTES=4194304
HEAD_SHA256="189ce8a43861ef044b01c351b2e4bd6403fb3beb42361773ea8677956861d601"
FIRST_ROW="0,R,126703661056,4096,1577808000000046"
ROW_RE='^[0-9]{1,3},[RW],[0-9]{1,20},[0-9]{1,10},[0-9]{16}$'
ALIBABA_README_URL="https://raw.githubusercontent.com/alibaba/block-traces/master/README.md"
CACHEMON_README_URL="https://raw.githubusercontent.com/cacheMon/cache_dataset/main/README.md"

fatal() { echo "FATAL: $*" >&2; exit 1; }

# 1. License and schema documents (small; validated by content, not hash, since
#    upstream READMEs may be edited cosmetically).
fetch_doc() {
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 120 --max-filesize 2000000 -A "$UA" -o "$out.part" "$url"
  mv "$out.part" "$out"
}
fetch_doc "$ALIBABA_README_URL" "$DOWNLOAD_DIR/alibaba_block-traces_README.md"
fetch_doc "$CACHEMON_README_URL" "$DOWNLOAD_DIR/cacheMon_cache_dataset_README.md"
A="$DOWNLOAD_DIR/alibaba_block-traces_README.md"
C="$DOWNLOAD_DIR/cacheMon_cache_dataset_README.md"
grep -q '^## License' "$A" || fatal "alibaba README lacks a License section"
grep -qF 'creativecommons.org/licenses/by/4.0' "$A" || fatal "alibaba README lacks the CC BY 4.0 link"
grep -qF '`offset`    | `uint64`' "$A" || fatal "alibaba README schema no longer documents offset as uint64"
grep -qF 'Creative Commons Attribution 4.0 International Public License (CC BY 4.0)' "$C" || fatal "cacheMon README lacks the CC BY 4.0 grant"
grep -qF '2020_alibabaBlock' "$C" || fatal "cacheMon README no longer lists the Alibaba block trace"
echo "license_docs_ok alibaba=CC-BY-4.0 cachemon=CC-BY-4.0"

# 2. Object identity: size and multipart ETag must match the pinned object.
hdr="$(curl --fail --silent --show-error --location --head --max-time 120 -A "$UA" "$OBJECT_URL" | tr -d '\r')"
size="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
etag="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}')"
[ "$size" = "$OBJECT_SIZE" ] || fatal "object size '$size' != pinned $OBJECT_SIZE"
[ "$etag" = "$OBJECT_ETAG" ] || fatal "object ETag '$etag' != pinned $OBJECT_ETAG"
echo "object_ok size=$size etag=$etag"

# 3. Bounded prefix with a hand-rolled resume: each attempt requests
#    bytes=<have>-<PREFIX_BYTES-1> into a fresh chunk file, checks the 206 and
#    Content-Range, then appends. (curl -C - combined with -r is unreliable.)
FINAL="$DOWNLOAD_DIR/alibabaBlock2020.csv.zst.prefix_0_$((PREFIX_BYTES - 1))"
PART="$FINAL.part"
CHUNK="$FINAL.chunk"
HDRS="$FINAL.hdrs"

head_sha() { head -c "$HEAD_BYTES" "$1" | sha256sum | cut -d' ' -f1; }

if [ -f "$FINAL" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
   && [ "$(stat -c%s "$FINAL")" = "$PREFIX_BYTES" ] && [ "$(head_sha "$FINAL")" = "$HEAD_SHA256" ]; then
  echo "cache_hit path=$FINAL"
else
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$FINAL" "$PART"
  touch "$PART"
  attempt=0
  while :; do
    have="$(stat -c%s "$PART")"
    [ "$have" -eq "$PREFIX_BYTES" ] && break
    if [ "$have" -gt "$PREFIX_BYTES" ]; then
      rm -f "$PART"; fatal "partial file overshot the pinned prefix ($have bytes)"
    fi
    attempt=$((attempt + 1))
    [ "$attempt" -le 40 ] || fatal "giving up after $((attempt - 1)) attempts at $have/$PREFIX_BYTES bytes"
    want_range="$have-$((PREFIX_BYTES - 1))"
    echo "[$(date -Is)] attempt=$attempt range=$want_range"
    rm -f "$CHUNK" "$HDRS"
    set +e
    curl --silent --show-error --location --fail \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      -H "If-Match: $OBJECT_ETAG" -r "$want_range" -A "$UA" \
      -D "$HDRS" -o "$CHUNK" "$OBJECT_URL"
    rc=$?
    set -e
    code="$(tr -d '\r' < "$HDRS" 2>/dev/null | awk '/^HTTP\//{c=$2} END{print c}')"
    crange="$(tr -d '\r' < "$HDRS" 2>/dev/null | awk -F': ' 'tolower($1)=="content-range"{v=$2} END{print v}')"
    if [ "$code" = "412" ]; then
      rm -f "$CHUNK"; fatal "upstream object changed (If-Match ETag failed)"
    fi
    if [ "$code" = "206" ] && [ "$crange" = "bytes $want_range/$OBJECT_SIZE" ] && [ -f "$CHUNK" ]; then
      got="$(stat -c%s "$CHUNK")"
      if [ "$got" -gt $((PREFIX_BYTES - have)) ]; then
        rm -f "$CHUNK"; fatal "server returned more bytes than requested ($got)"
      fi
      cat "$CHUNK" >> "$PART"
      echo "appended bytes=$got total=$((have + got)) curl_rc=$rc"
    else
      echo "WARN: attempt failed curl_rc=$rc http=$code content_range='$crange'; retrying in 10 s"
      sleep 10
    fi
    rm -f "$CHUNK" "$HDRS"
  done

  # Semantic validation before the rename.
  [ "$(head -c 4 "$PART" | od -An -tx1 | tr -d ' \n')" = "28b52ffd" ] || { rm -f "$PART"; fatal "prefix does not start with a zstd frame"; }
  [ "$(head_sha "$PART")" = "$HEAD_SHA256" ] || { rm -f "$PART"; fatal "sha256 of the first 4 MiB does not match the pin"; }
  mv "$PART" "$FINAL"
fi

# Decode checks on the final prefix: first rows and the tail of the whole prefix.
set +e +o pipefail
first_rows="$(head -c "$HEAD_BYTES" "$FINAL" | zstd -dcq 2>/dev/null | head -n 2000)"
zstd -dc -- "$FINAL" 2> "$LOG_DIR/zstd_tail.err" | tail -c 65536 > "$DOWNLOAD_DIR/decoded_tail.txt"
zrc="${PIPESTATUS[0]}"
set -e -o pipefail
[ "$(printf '%s\n' "$first_rows" | head -n 1)" = "$FIRST_ROW" ] || fatal "first decoded row differs from the pinned row"
[ "$(printf '%s\n' "$first_rows" | grep -cvE "$ROW_RE")" = "0" ] || fatal "malformed rows among the first 2000"
if [ "$zrc" != "0" ] && ! grep -qi 'premature end' "$LOG_DIR/zstd_tail.err"; then
  fatal "zstd failed on the prefix with an unexpected error: $(head -c 300 "$LOG_DIR/zstd_tail.err")"
fi
# Drop the first (cut by tail -c) and last (truncated) lines; all others must parse.
tail_rows="$(sed '1d;$d' "$DOWNLOAD_DIR/decoded_tail.txt")"
[ -n "$tail_rows" ] || fatal "no complete rows decoded at the prefix tail"
[ "$(printf '%s\n' "$tail_rows" | grep -cvE "$ROW_RE")" = "0" ] || fatal "malformed rows at the prefix tail"
last_ts="$(printf '%s\n' "$tail_rows" | tail -n 1 | cut -d, -f5)"
echo "prefix_ok bytes=$(stat -c%s "$FINAL") head_sha256=$HEAD_SHA256 zstd_rc=$zrc last_complete_ts_us=$last_ts covered_seconds=$(( (last_ts - 1577808000000000) / 1000000 ))"
echo "prefix_sha256=$(sha256sum "$FINAL" | cut -d' ' -f1)"
rm -f "$DOWNLOAD_DIR/decoded_tail.txt"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
