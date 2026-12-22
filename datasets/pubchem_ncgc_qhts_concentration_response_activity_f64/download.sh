#!/usr/bin/env bash
# Fetch the pinned NCGC qHTS primary-screen data tables (<AID>.csv.gz members)
# out of the PubChem BioAssay CSV/Data range zips by HTTP byte range, without
# downloading the 40 MB - 950 MB range zips themselves.
#
#   1. PubChem FTP README (Fair Use Disclaimer) + CSV README (format).
#   2. PUG REST summary/description JSON for the pinned AIDs: SourceName NCGC,
#      SIDCountAll >= 300k (pinned), project category mlpcn, and every
#      'Activity at <conc> uM' result a float PERCENT concentration-response
#      column with no readout prefix.
#   3. Per range zip: suffix-range GET of the tail, parse the central
#      directory (offsets re-derived on every run; the zips are regenerated),
#      check each pinned member's CRC32 and size.
#   4. Per AID: range GET of the local header, then of exactly the member's
#      compressed bytes (resumable), raw inflate + CRC32 check -> <AID>.csv.gz,
#      then a full semantic parse of the table (scripts/qhts.py validate).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="pubchem_ncgc_qhts_concentration_response_activity_f64"
AIDS_TSV="$RECIPE_DIR/aids.tsv"
HELPER="$RECIPE_DIR/scripts/qhts.py"
BASE_URL="https://ftp.ncbi.nlm.nih.gov/pubchem/Bioassay/CSV/Data"
FTP_README_URL="https://ftp.ncbi.nlm.nih.gov/pubchem/README"
CSV_README_URL="https://ftp.ncbi.nlm.nih.gov/pubchem/Bioassay/CSV/README"
PUG_URL="https://pubchem.ncbi.nlm.nih.gov/rest/pug/assay/aid"
TAIL_BYTES=262144

case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/metadata"
WORK_DIR="$DOWNLOAD_DIR/work"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
mkdir -p "$DOWNLOAD_DIR" "$META_DIR" "$WORK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

py() { python3 -I "$HELPER" "$@"; }

fetch_small() {
  local url="$1" out="$2" code
  code="$(curl -sS -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 300 \
    --max-filesize 20000000 -A "$UA" -o "$out.part" -w '%{http_code}' "$url" || true)"
  if [ "$code" != "200" ]; then
    rm -f "$out.part"; echo "FATAL: HTTP '$code' for $url" >&2; exit 1
  fi
  mv "$out.part" "$out"
}

# 1) License and format documentation.
fetch_small "$FTP_README_URL" "$META_DIR/pubchem_README"
py check-license --readme "$META_DIR/pubchem_README"
fetch_small "$CSV_README_URL" "$META_DIR/bioassay_csv_README"
grep -q "PUBCHEM_RESULT_TAG" "$META_DIR/bioassay_csv_README" || {
  echo "FATAL: BioAssay CSV README no longer documents the CSV layout" >&2; exit 1; }

# 2) Assay metadata from PUG REST (small JSON pages).
mapfile -t AIDS < <(awk -F'\t' 'NR>1 && $1!="" {print $1}' "$AIDS_TSV")
echo "pinned_aids=${#AIDS[@]}"
[ "${#AIDS[@]}" -ge 20 ] || { echo "FATAL: aids.tsv lists too few AIDs" >&2; exit 1; }
all_ids="$(IFS=,; echo "${AIDS[*]}")"
fetch_small "$PUG_URL/$all_ids/summary/JSON" "$META_DIR/summary.json"
descr_args=()
for ((i = 0; i < ${#AIDS[@]}; i += 16)); do
  ids="$(IFS=,; echo "${AIDS[*]:i:16}")"
  fetch_small "$PUG_URL/$ids/description/JSON" "$META_DIR/description_$i.json"
  descr_args+=(--descr "$META_DIR/description_$i.json")
  sleep 1
done
py check-metadata --summary "$META_DIR/summary.json" "${descr_args[@]}" --aids-tsv "$AIDS_TSV"

# 3) Central directories of the range zips (re-derived on every run).
mapfile -t ZIPS < <(awk -F'\t' 'NR>1 && $2!="" {print $2}' "$AIDS_TSV" | sort -u)
: > "$WORK_DIR/members.tsv"
for z in "${ZIPS[@]}"; do
  url="$BASE_URL/$z"
  want="$TAIL_BYTES"
  for attempt in 1 2; do
    code="$(curl -sS -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 300 \
      -A "$UA" -r "-$want" -D "$WORK_DIR/$z.tail.hdr" -o "$WORK_DIR/$z.tail" \
      -w '%{http_code}' "$url" || true)"
    if [ "$code" != "206" ]; then
      echo "FATAL: tail GET of $url returned HTTP '$code' (expected 206)" >&2; exit 1
    fi
    total="$(tr -d '\r' < "$WORK_DIR/$z.tail.hdr" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); t=a[2]} END{print t}')"
    case "$total" in ''|*[!0-9]*) echo "FATAL: no Content-Range total for $url" >&2; exit 1 ;; esac
    set +e
    out="$(py zip-locate --tail "$WORK_DIR/$z.tail" --total "$total" --zip-name "$z" \
      --aids-tsv "$AIDS_TSV" --out "$WORK_DIR/$z.members.tsv" 2>&1)"
    rc=$?
    set -e
    echo "$out"
    if [ "$rc" = 0 ]; then break; fi
    need="$(printf '%s\n' "$out" | awk '$1=="NEED_TAIL"{print $2}')"
    if [ "$rc" = 4 ] && [ -n "$need" ] && [ "$attempt" = 1 ]; then
      want="$need"; continue
    fi
    echo "FATAL: could not locate members in $z" >&2; exit 1
  done
  echo "zip=$z total_bytes=$total"
  awk -v z="$z" -F'\t' '{print z"\t"$0}' "$WORK_DIR/$z.members.tsv" >> "$WORK_DIR/members.tsv"
done
[ "$(wc -l < "$WORK_DIR/members.tsv")" = "${#AIDS[@]}" ] || {
  echo "FATAL: located $(wc -l < "$WORK_DIR/members.tsv") members, expected ${#AIDS[@]}" >&2; exit 1; }

# 4) Members by byte range.
while IFS=$'\t' read -r z aid name lho csize usize crc method; do
  url="$BASE_URL/$z"
  gz="$DOWNLOAD_DIR/$aid.csv.gz"
  okf="$DOWNLOAD_DIR/$aid.validated.json"
  if [ -s "$gz" ] && [ -s "$okf" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && [ "$(wc -c < "$gz" | tr -d ' ')" = "$usize" ] \
     && python3 -I -c 'import sys,zlib; sys.exit(0 if "%08x"%zlib.crc32(open(sys.argv[1],"rb").read())==sys.argv[2] else 1)' "$gz" "$crc"; then
    echo "cache_hit aid=$aid"
    continue
  fi
  rm -f "$gz" "$okf"
  hdr="$WORK_DIR/$aid.lochdr"
  code="$(curl -sS -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 -A "$UA" \
    -r "$lho-$((lho + 1023))" -o "$hdr" -w '%{http_code}' "$url" || true)"
  [ "$code" = "206" ] || { echo "FATAL: local header GET for AID $aid returned HTTP '$code'" >&2; exit 1; }
  off="$(py local-offset --hdr "$hdr" --name "$name")"
  start=$((lho + off)); end=$((start + csize - 1))
  part="$WORK_DIR/$aid.zipdata.part"; chunk="$WORK_DIR/$aid.zipdata.chunk"; rng="$WORK_DIR/$aid.zipdata.range"
  if [ ! -f "$rng" ] || [ "$(cat "$rng")" != "$z $start $end $crc" ]; then
    rm -f "$part"; echo "$z $start $end $crc" > "$rng"
  fi
  touch "$part"
  attempt=0
  while :; do
    have="$(wc -c < "$part" | tr -d ' ')"
    [ "$have" -ge "$csize" ] && break
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 30 ]; then
      echo "FATAL: AID $aid still incomplete after $((attempt - 1)) attempts ($have/$csize)" >&2; exit 1
    fi
    echo "aid=$aid range attempt=$attempt bytes=$((start + have))-$end"
    rm -f "$chunk"
    code="$(curl -sS -L --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$((csize - have))" -A "$UA" \
      -r "$((start + have))-$end" -o "$chunk" -w '%{http_code}' "$url" || true)"
    if [ "$code" = "206" ] && [ -f "$chunk" ]; then
      got="$(wc -c < "$chunk" | tr -d ' ')"
      [ "$got" -le "$((csize - have))" ] || { echo "FATAL: server returned too many bytes" >&2; exit 1; }
      cat "$chunk" >> "$part"; rm -f "$chunk"
    elif [ "$code" = "200" ]; then
      echo "FATAL: server ignored the Range request (HTTP 200)" >&2; rm -f "$chunk"; exit 1
    else
      echo "WARN: range GET returned HTTP '$code'; retrying" >&2; rm -f "$chunk"; sleep 10
    fi
  done
  [ "$(wc -c < "$part" | tr -d ' ')" = "$csize" ] || { echo "FATAL: AID $aid size mismatch" >&2; exit 1; }
  py inflate --zipdata "$part" --method "$method" --crc "$crc" --size "$usize" --out "$gz"
  rm -f "$part" "$rng" "$hdr"
  if [ "$(head -c 3 "$gz" | od -An -tx1 | tr -d ' \n')" != "1f8b08" ]; then
    rm -f "$gz"; echo "FATAL: AID $aid member is not a gzip stream" >&2; exit 1
  fi
  if ! py validate --gz "$gz" --aid "$aid" --out "$okf.tmp"; then
    rm -f "$okf.tmp"; echo "FATAL: AID $aid failed semantic validation (kept $gz for inspection)" >&2; exit 1
  fi
  mv "$okf.tmp" "$okf"
done < "$WORK_DIR/members.tsv"

n_ok="$(ls "$DOWNLOAD_DIR"/*.validated.json 2>/dev/null | wc -l)"
[ "$n_ok" = "${#AIDS[@]}" ] || { echo "FATAL: $n_ok validated members, expected ${#AIDS[@]}" >&2; exit 1; }
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$n_ok"
