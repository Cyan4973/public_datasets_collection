#!/usr/bin/env bash
# Range-fetch, for each of the 14 pinned SEC Form N-PORT quarterly data sets
# (every Q2 and Q4 data set, 2019q4 .. 2026q2), only what the build needs:
#   cd.bin          central directory + EOCD          [cd_offset, EOF)
#   prefix.bin      small members before the holding  [0, holding_lho)
#                   (nport_metadata.json, nport_readme.htm, SUBMISSION.tsv, ...)
#   holding.member  FUND_REPORTED_HOLDING.tsv local header + deflate data
# The full zips (240-507 MB each) are never fetched. Every range response must
# be HTTP 206 with the expected Content-Range total (= pinned zip size) and the
# pinned Last-Modified; the parsed central directory must match the pinned
# member offset / sizes / CRC-32; the member is fully re-inflated and its
# CRC-32 and uncompressed size checked; the readme and metadata must still
# define CURRENCY_VALUE as Form N-PORT Item C.2.c "Value".
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sec_nport_fund_holding_value_usd_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
MARK_DIR="$DOWNLOAD_DIR/.validated"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/resources.tsv"
PARSER="$RECIPE_DIR/scripts/nport_value.py"
LISTING_URL="https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets"
POLICY_URL="https://www.sec.gov/privacy"
# SEC fair-access policy: declare who you are; override with your own contact.
UA="${SEC_USER_AGENT:-openzl-public-datasets-collection/1.0 (research dataset recipe; contact: openzl-datasets@example.org)}"

mkdir -p "$DOWNLOAD_DIR" "$META_DIR" "$MARK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

fetch_small() {
  local url="$1" out="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
  sleep 1
}

# 1. Listing page (cross-check that pinned URLs are still listed) and the
#    sec.gov policy page carrying the redistribution statement (fatal if gone).
fetch_small "$LISTING_URL" "$META_DIR/form-n-port-data-sets.html"
fetch_small "$POLICY_URL" "$META_DIR/sec_privacy.html"

python3 -I - "$META_DIR/sec_privacy.html" "$META_DIR/form-n-port-data-sets.html" "$RESOURCES" <<'PY'
import html, re, sys
def text(p):
    t = open(p, encoding="utf-8", errors="replace").read()
    t = re.sub(r"<script.*?</script>", " ", t, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t).replace("\u2019", "'")
needle = ("Information presented on sec.gov is considered public information and may be copied or "
          "further distributed by users of the web site without the SEC's permission")
if needle not in text(sys.argv[1]):
    sys.exit("FATAL: sec.gov policy page no longer carries the expected redistribution statement")
print("license_statement_ok=1")
raw = open(sys.argv[2], encoding="utf-8", errors="replace").read()
listed = set(re.findall(r'href="(/files/[^"]*form-n-port-data-sets/[^"]*_nport\.zip)"', raw))
pinned = {ln.split("\t")[1].replace("https://www.sec.gov", "")
          for ln in open(sys.argv[3]).read().splitlines()[1:] if ln.strip()}
missing = sorted(pinned - listed)
print(f"listing_links={len(listed)} pinned={len(pinned)} pinned_not_listed={len(missing)}")
for m in missing:
    print(f"WARNING: pinned URL not on listing page (still fetched): {m}")
PY

# fetch_range URL START END OUT TOTAL LASTMOD
# Resumable byte-range fetch: appends to OUT.part from its current length;
# each attempt must be answered with HTTP 206, Content-Range
# "bytes FROM-END/TOTAL" and the pinned Last-Modified. Stall-based abort
# (--speed-limit/--speed-time), no overall --max-time.
fetch_range() {
  local url="$1" start="$2" end="$3" out="$4" total="$5" lastmod="$6"
  local want=$((end - start + 1)) part="$4.part" hdr="$4.hdr" have from attempt status crange lm rc
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$want" ]; then
    return 0
  fi
  rm -f "$out"
  for attempt in $(seq 1 15); do
    have=0
    [ -f "$part" ] && have="$(wc -c < "$part" | tr -d ' ')"
    if [ "$have" -gt "$want" ]; then
      echo "discarding oversized partial $part ($have > $want)"; rm -f "$part"; have=0
    fi
    [ "$have" = "$want" ] && break
    from=$((start + have))
    rc=0
    rm -f "$hdr"
    curl --fail --location --silent --show-error \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --user-agent "$UA" --range "$from-$end" --dump-header "$hdr" \
      "$url" >> "$part" < /dev/null || rc=$?
    sleep 1
    touch "$hdr"
    # Last real status line (proxy CONNECT replies are skipped).
    status="$(tr -d '\r' < "$hdr" | awk '/^HTTP\// && !/Connection established/{s=$2} END{print s}')"
    crange="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{v=$2" "$3} END{print v}')"
    lm="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="last-modified:"{sub(/^[^:]*: /,""); v=$0} END{print v}')"
    if [ -n "$status" ] && [ "$status" != "206" ]; then
      echo "FATAL: $url range $from-$end answered HTTP $status (expected 206)" >&2
      rm -f "$part"; exit 1
    fi
    if [ -n "$crange" ] && [ "$crange" != "bytes $from-$end/$total" ]; then
      echo "FATAL: $url Content-Range '$crange' != 'bytes $from-$end/$total' (upstream changed? re-pin resources.tsv)" >&2
      rm -f "$part"; exit 1
    fi
    if [ -n "$lm" ] && [ "$lm" != "$lastmod" ]; then
      echo "FATAL: $url Last-Modified '$lm' != pinned '$lastmod' (upstream re-published? re-pin resources.tsv)" >&2
      rm -f "$part"; exit 1
    fi
    if [ "$rc" != 0 ]; then
      echo "curl exit $rc on $url range $from-$end (attempt $attempt); resuming"
      sleep $((attempt * 5))
    fi
  done
  have="$(wc -c < "$part" | tr -d ' ')"
  if [ "$have" != "$want" ]; then
    echo "FATAL: $out got $have bytes, expected $want after retries" >&2
    exit 1
  fi
  mv "$part" "$out"
  rm -f "$hdr"
}

count=0
total_bytes=0
while IFS=$'\t' read -r label url size lastmod cdoff cdsize lho lhl cs us crc; do
  [ "$label" = "label" ] && continue
  qdir="$DOWNLOAD_DIR/$label"
  mark="$MARK_DIR/$label.ok"
  mkdir -p "$qdir"
  member_end=$((lho + lhl + cs - 1))
  got_bytes=$((size - cdoff + lho + lhl + cs))
  if [ -f "$mark" ] && [ "$(cat "$mark")" = "$size:$lho:$cs:$crc" ] \
     && [ "$(wc -c < "$qdir/holding.member" | tr -d ' ')" = "$((lhl + cs))" ]; then
    echo "cache_hit $label bytes=$got_bytes"
  else
    rm -f "$mark"
    echo "fetching $label: cd=[$cdoff,$((size - 1))] prefix=[0,$((lho - 1))] member=[$lho,$member_end] ($((lhl + cs)) bytes)"
    fetch_range "$url" "$cdoff" "$((size - 1))" "$qdir/cd.bin" "$size" "$lastmod"
    fetch_range "$url" 0 "$((lho - 1))" "$qdir/prefix.bin" "$size" "$lastmod"
    fetch_range "$url" "$lho" "$member_end" "$qdir/holding.member" "$size" "$lastmod"
    python3 -I "$PARSER" validate --resources "$RESOURCES" --label "$label" --dir "$qdir" < /dev/null
    printf '%s' "$size:$lho:$cs:$crc" > "$mark"
  fi
  count=$((count + 1))
  total_bytes=$((total_bytes + got_bytes))
done < "$RESOURCES"

if [ "$count" != 14 ]; then
  echo "FATAL: expected 14 data sets, processed $count" >&2
  exit 1
fi
(cd "$DOWNLOAD_DIR" && sha256sum ./*/cd.bin ./*/prefix.bin ./*/holding.member > SHA256SUMS)
echo "data_sets=$count fetched_range_bytes=$total_bytes sha256sums=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
