#!/usr/bin/env bash
# Download the 11 FEC Operating Expenditures bulk zips (oppexp04.zip ..
# oppexp24.zip, two-year cycles 2004..2024), the oppexp header file and the
# file-description page (schema + "produced and disseminated at U.S. taxpayer
# expense" statement).
#
# Integrity:
# - 2004..2020 (drift=pinned in resources.tsv): the served Content-Length and
#   S3 ETag must equal the pins; the downloaded bytes must reproduce the
#   multipart ETag, the s3cmd full-file md5 (2004..2014) and the zip member
#   CRC-32 / uncompressed size.
# - 2022 and 2024 (drift=live) are regenerated weekly by the FEC: their size,
#   ETag and Last-Modified are captured by a HEAD at download time, a partial
#   file is resumed only if the ETag is unchanged, and the bytes must reproduce
#   the captured multipart ETag (one fresh retry if the object changed mid-way).
# - Every zip is fully re-inflated (CRC-32 checked) and every line's field
#   count is checked; a provenance record per cycle (size, ETag, md5, sha256,
#   member CRC) is written and required by build.sh / verify.sh.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fec_oppexp_committee_disbursement_amount_cents_i64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
PROV_DIR="$DOWNLOAD_DIR/provenance"
MARK_DIR="$DOWNLOAD_DIR/.validated"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/resources.tsv"
PARSER="$RECIPE_DIR/scripts/oppexp.py"
DESC_URL="https://www.fec.gov/campaign-finance-data/operating-expenditures-file-description/"
HEADER_URL="https://www.fec.gov/files/bulk-downloads/data_dictionaries/oppexp_header_file.csv"
EXPECTED_ZIPS=11

mkdir -p "$DOWNLOAD_DIR" "$META_DIR" "$PROV_DIR" "$MARK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

fetch_small() {
  local url="$1" out="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --output "$out.part" "$url" < /dev/null
  mv "$out.part" "$out"
}

fetch_small "$DESC_URL" "$META_DIR/operating_expenditures_file_description.html"
fetch_small "$HEADER_URL" "$META_DIR/oppexp_header_file.csv"

python3 -I - "$META_DIR/operating_expenditures_file_description.html" "$META_DIR/oppexp_header_file.csv" <<'PY'
import html, re, sys
t = open(sys.argv[1], encoding="utf-8", errors="replace").read()
t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", t, flags=re.S)
t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))
for needle in ("produced and disseminated at U.S. taxpayer expense", "TRANSACTION_AMT",
               "NUMBER (14,2)", "MEMO_CD"):
    if needle not in t:
        sys.exit(f"FATAL: file description page lacks {needle!r}")
want = ("CMTE_ID,AMNDT_IND,RPT_YR,RPT_TP,IMAGE_NUM,LINE_NUM,FORM_TP_CD,SCHED_TP_CD,NAME,CITY,STATE,"
        "ZIP_CODE,TRANSACTION_DT,TRANSACTION_AMT,TRANSACTION_PGI,PURPOSE,CATEGORY,CATEGORY_DESC,MEMO_CD,"
        "MEMO_TEXT,ENTITY_TP,SUB_ID,FILE_NUM,TRAN_ID,BACK_REF_TRAN_ID")
hdr = open(sys.argv[2], encoding="latin-1").read().strip().lstrip("\ufeff")
if hdr != want:
    sys.exit(f"FATAL: oppexp header file changed: {hdr!r}")
cols = hdr.split(",")
assert cols[13] == "TRANSACTION_AMT" and cols[18] == "MEMO_CD" and len(cols) == 25
print("description_page_ok=1 header_ok=1 columns=25 TRANSACTION_AMT_index=13")
PY

head_info() {  # prints: status size etag last_modified (tab separated)
  local url="$1" hdr="$2"
  curl --fail --silent --show-error --location --head --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 60 --dump-header "$hdr" --output /dev/null "$url" < /dev/null
  python3 -I "$PARSER" parse-head --headers "$hdr"
}

fetch_cycle() {  # cycle url drift size_pin etag_pin ; returns 0 on validated success, 2 on live-object change
  local cycle="$1" url="$2" drift="$3"
  local name="${url##*/}"
  local out="$DOWNLOAD_DIR/$name" part="$DOWNLOAD_DIR/$name.part"
  local info status size etag lastmod
  info="$(head_info "$url" "$META_DIR/head_$cycle.txt")"
  IFS=$'\t' read -r status size etag lastmod <<< "$info"
  echo "cycle=$cycle served size=$size etag=$etag last_modified='$lastmod' drift=$drift"
  if [ "$drift" = "pinned" ] && { [ "$size" != "$4" ] || [ "$etag" != "$5" ]; }; then
    echo "FATAL: cycle $cycle served size/etag $size/$etag != pinned $4/$5 (FEC re-published a closed cycle; re-pin deliberately)" >&2
    exit 1
  fi
  local mark="$MARK_DIR/$name.ok" want_mark="$size:$etag"
  if [ -f "$out" ] && [ -f "$mark" ] && [ -f "$PROV_DIR/$cycle.json" ] \
     && [ "$(cat "$mark")" = "$want_mark" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ]; then
    echo "cache_hit $name bytes=$size etag=$etag"
    return 0
  fi
  rm -f "$mark"
  if [ -f "$out" ]; then
    echo "discarding stale $name (not validated against etag $etag)"
    rm -f "$out"
  fi
  if [ -f "$part" ]; then
    if [ "$(cat "$part.etag" 2>/dev/null || true)" != "$etag" ] \
       || [ "$(wc -c < "$part" | tr -d ' ')" -gt "$size" ]; then
      echo "discarding partial $name.part (etag changed or oversized)"
      rm -f "$part" "$part.etag"
    fi
  fi
  printf '%s' "$etag" > "$part.etag"
  if [ ! -f "$part" ] || [ "$(wc -c < "$part" | tr -d ' ')" -lt "$size" ]; then
    echo "downloading $url expected_bytes=$size"
    curl --fail --location --silent --show-error --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --output "$part" "$url" < /dev/null
  fi
  local got
  got="$(wc -c < "$part" | tr -d ' ')"
  if [ "$got" != "$size" ]; then
    echo "size mismatch $name: got $got expected $size"
    rm -f "$part" "$part.etag"
    [ "$drift" = "live" ] && return 2
    echo "FATAL: $name size $got != served/pinned $size" >&2
    exit 1
  fi
  if ! python3 -I "$PARSER" validate-zip --resources "$RESOURCES" --cycle "$cycle" --zip "$part" \
       --size "$size" --etag "$etag" --last-modified "$lastmod" --fetched-at "$(date -Is)" \
       --out "$PROV_DIR/$cycle.json" < /dev/null; then
    rm -f "$part" "$part.etag" "$PROV_DIR/$cycle.json"
    [ "$drift" = "live" ] && return 2
    echo "FATAL: $name failed semantic validation" >&2
    exit 1
  fi
  mv "$part" "$out"
  rm -f "$part.etag"
  printf '%s' "$want_mark" > "$mark"
  return 0
}

total=0
count=0
exec 3< "$RESOURCES"
while IFS=$'\t' read -r cycle url size_pin etag_pin lastmod_pin md5_pin drift member crc usize <&3; do
  [ "$cycle" = "cycle" ] && continue
  if [ "$drift" = "pinned" ]; then
    fetch_cycle "$cycle" "$url" "$drift" "$size_pin" "$etag_pin"
  else
    rc=0
    fetch_cycle "$cycle" "$url" "$drift" "$size_pin" "$etag_pin" || rc=$?
    if [ "$rc" = "2" ]; then
      echo "cycle=$cycle live object changed or failed validation; one fresh retry"
      fetch_cycle "$cycle" "$url" "$drift" "$size_pin" "$etag_pin" || { echo "FATAL: cycle $cycle failed twice" >&2; exit 1; }
    elif [ "$rc" != "0" ]; then
      exit "$rc"
    fi
  fi
  total=$((total + $(wc -c < "$DOWNLOAD_DIR/${url##*/}" | tr -d ' ')))
  count=$((count + 1))
done
exec 3<&-

if [ "$count" != "$EXPECTED_ZIPS" ]; then
  echo "FATAL: expected $EXPECTED_ZIPS cycle zips, processed $count" >&2
  exit 1
fi
(cd "$DOWNLOAD_DIR" && sha256sum ./*.zip > SHA256SUMS)
cat "$DOWNLOAD_DIR/SHA256SUMS"
echo "zips=$count total_zip_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
