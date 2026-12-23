#!/usr/bin/env bash
# Fetch the pinned leading byte range 0..16777215 (16 MiB) of each of the 25
# daily files dated the 1st of Jan/Apr/Jul/Oct, 2019-01-01..2025-01-01
# (scripts/resources.tsv), plus the three small documents carrying the field
# schema and the CC0 dedication. Nothing else is downloaded.
#
# Per file: the server must answer 206 with Content-Range
# "bytes <have>-16777215/<pinned total>", the pinned Last-Modified, and must
# honour If-Match on the pinned ETag (412 = upstream changed -> fatal).
# --max-filesize stops a server that ignores the Range header from sending the
# whole 0.5-1.4 GB file. Partial prefixes resume by appending ranged chunks.
# HTTP 429 (rate limit; seen from the egress proxy during probing) is retried
# with back-off.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="wikimedia_mediacounts_daily_file_transfer_bytes_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets/1.0 (numeric dataset collection; one ranged GET at a time)"
BASE="https://dumps.wikimedia.org/other/mediacounts"
PREFIX_BYTES=16777216
LAST=$((PREFIX_BYTES - 1))
RESOURCES="$RECIPE_DIR/scripts/resources.tsv"
SHA_LOG="$DOWNLOAD_DIR/prefix_sha256.tsv"

fatal() { echo "FATAL: $*" >&2; exit 1; }

# 1. Schema and license documents (validated by content; hashes logged).
fetch_doc() {
  local url="$1" out="$2" n=0
  until curl --fail --silent --show-error --location --retry 5 --retry-delay 10 \
      --max-time 120 --max-filesize 2000000 -A "$UA" -o "$out.part" "$url"; do
    n=$((n + 1)); [ "$n" -lt 5 ] || fatal "cannot fetch $url"; sleep 30
  done
  mv "$out.part" "$out"
  echo "doc $(sha256sum "$out" | cut -d' ' -f1) $(stat -c%s "$out") $url"
}
fetch_doc "$BASE/README.txt" "$DOWNLOAD_DIR/README.txt"
fetch_doc "$BASE/readme.html" "$DOWNLOAD_DIR/readme.html"
fetch_doc "https://dumps.wikimedia.org/legal.html" "$DOWNLOAD_DIR/legal.html"
grep -qF 'Total number of response bytes sent to the users for that file' "$DOWNLOAD_DIR/README.txt" \
  || fatal "README.txt no longer documents field 2 as total response bytes"
grep -qF '|     25  | Total number of transfers with an empty or invalid Referer.' "$DOWNLOAD_DIR/README.txt" \
  || fatal "README.txt no longer documents a 25-field layout"
grep -qF 'All Analytics datasets are available under the' "$DOWNLOAD_DIR/readme.html" \
  || fatal "mediacounts readme.html lacks the Analytics license sentence"
grep -qF 'Creative Commons CC0 dedication' "$DOWNLOAD_DIR/readme.html" \
  || fatal "mediacounts readme.html lacks the CC0 dedication"
grep -qF 'All Analytics datasets are available under the <a href="https://creativecommons.org/publicdomain/zero/1.0/">Creative Commons Zero (CC0) public domain dedication</a>' "$DOWNLOAD_DIR/legal.html" \
  || fatal "legal.html lacks the Analytics CC0 sentence"
echo "license_docs_ok license=CC0-1.0 schema_fields=25"

# 2. Leading ranges.
hdr_val() { tr -d '\r' < "$1" | awk -v k="$2" -F': ' 'tolower($1)==k{v=$2} END{print v}'; }
hdr_code() { tr -d '\r' < "$1" | awk '/^HTTP\//{c=$2} END{print c}'; }

: > "$SHA_LOG.new"
count=0
exec 3< "$RESOURCES"
while IFS=$'\t' read -r -u 3 date total etag lastmod pinned_sha; do
  [ "$date" = "date" ] && continue
  [ -n "$date" ] || continue
  count=$((count + 1))
  year="${date:0:4}"
  url="$BASE/daily/$year/mediacounts.$date.v00.tsv.bz2"
  final="$DOWNLOAD_DIR/mediacounts.$date.v00.tsv.bz2.prefix_0_$LAST"
  part="$final.part"; chunk="$final.chunk"; hdrs="$final.hdrs"

  if [ -f "$final" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ "$(stat -c%s "$final")" = "$PREFIX_BYTES" ] \
     && { [ -z "$pinned_sha" ] || [ "$(sha256sum "$final" | cut -d' ' -f1)" = "$pinned_sha" ]; }; then
    echo "cache_hit date=$date"
  else
    [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$final" "$part"
    rm -f "$final"
    touch "$part"
    attempt=0
    while :; do
      have="$(stat -c%s "$part")"
      [ "$have" -eq "$PREFIX_BYTES" ] && break
      [ "$have" -lt "$PREFIX_BYTES" ] || { rm -f "$part"; fatal "$date: partial overshot ($have bytes)"; }
      attempt=$((attempt + 1))
      [ "$attempt" -le 30 ] || fatal "$date: giving up after $((attempt - 1)) attempts at $have/$PREFIX_BYTES bytes"
      want="$have-$LAST"
      echo "[$(date -Is)] date=$date attempt=$attempt range=$want"
      rm -f "$chunk" "$hdrs"
      set +e
      curl --silent --show-error --location --fail \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize "$PREFIX_BYTES" \
        -H "If-Match: $etag" -r "$want" -A "$UA" \
        -D "$hdrs" -o "$chunk" "$url"
      rc=$?
      set -e
      code="$(hdr_code "$hdrs" 2>/dev/null || true)"
      crange="$(hdr_val "$hdrs" content-range 2>/dev/null || true)"
      lm="$(hdr_val "$hdrs" last-modified 2>/dev/null || true)"
      if [ "$code" = "412" ]; then rm -f "$chunk"; fatal "$date: upstream file changed (If-Match $etag failed)"; fi
      if [ "$code" = "404" ]; then rm -f "$chunk" "$part"; fatal "$date: 404 (declared date missing upstream; do not substitute)"; fi
      if [ "$code" = "206" ] && [ "$crange" = "bytes $want/$total" ] && [ "$lm" = "$lastmod" ] && [ -f "$chunk" ]; then
        got="$(stat -c%s "$chunk")"
        [ "$got" -le $((PREFIX_BYTES - have)) ] || { rm -f "$chunk"; fatal "$date: server sent more than requested ($got)"; }
        cat "$chunk" >> "$part"
        echo "appended date=$date bytes=$got total=$((have + got)) curl_rc=$rc"
      else
        wait_s=15
        [ "$code" = "429" ] && wait_s=$((60 * (attempt < 5 ? attempt : 5)))
        echo "WARN: date=$date curl_rc=$rc http=$code content_range='$crange' last_modified='$lm'; retry in ${wait_s}s"
        sleep "$wait_s"
      fi
      rm -f "$chunk" "$hdrs"
    done
    sha="$(sha256sum "$part" | cut -d' ' -f1)"
    if [ -n "$pinned_sha" ] && [ "$sha" != "$pinned_sha" ]; then
      rm -f "$part"; fatal "$date: prefix sha256 $sha != pinned $pinned_sha"
    fi
    python3 -I "$RECIPE_DIR/scripts/mediacounts.py" check-prefix "$part" || { rm -f "$part"; fatal "$date: prefix failed semantic validation"; }
    mv "$part" "$final"
    sleep 5   # be gentle with dumps.wikimedia.org and the egress proxy rate limit
  fi
  sha="$(sha256sum "$final" | cut -d' ' -f1)"
  [ -z "$pinned_sha" ] || [ "$sha" = "$pinned_sha" ] || fatal "$date: cached prefix sha256 mismatch"
  printf '%s\t%s\t%s\n' "$date" "$sha" "${pinned_sha:-unpinned}" >> "$SHA_LOG.new"
  echo "prefix_ok date=$date total=$total sha256=$sha pin=${pinned_sha:+pinned}"
done
exec 3<&-
mv "$SHA_LOG.new" "$SHA_LOG"
[ "$count" = "25" ] || fatal "expected 25 dates in resources.tsv, found $count"
echo "prefixes_ok count=$count bytes_each=$PREFIX_BYTES sha_log=$SHA_LOG"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
