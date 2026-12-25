#!/usr/bin/env bash
# Download the USAspending Award Data Archive "Full" financial-assistance zip
# of the U.S. Department of Agriculture (toptier code 012) for the 16 fiscal
# years listed in resources.tsv (FY2007..FY2017 and FY2022..FY2026; the four
# largest archives FY2018..FY2021, 1.74 GB, are deliberately not taken).
#
# - Each FY's current archive name (FY<YYYY>_012_Assistance_Full_<YYYYMMDD>.zip,
#   regenerated monthly) is resolved through the public API
#   POST /api/v2/bulk_download/list_monthly_files {agency:14, fiscal_year, type:"assistance"};
#   only the single FY<YYYY> Full entry is accepted, never the FY(All) Delta file.
# - files.usaspending.gov answers Range requests with 416 (accept-ranges: none),
#   so a transfer cannot be resumed: each attempt restarts the whole file into a
#   .part, with stall detection (--speed-limit/--speed-time) and no hard timeout.
# - A .part is accepted only if its size equals the served Content-Length, the
#   zip opens, every member passes CRC (zipfile.testzip), the members are
#   FY<YYYY>_012_Assistance_Full_<date>_<n>.csv with parts 1..n, and every part
#   starts with the pinned 116-column header. A provenance JSON (name, size,
#   ETag, Last-Modified, sha256, member CRCs) is written per FY and required by
#   build.sh / verify.sh. A new regeneration date replaces the older archive.
# - The public data dictionary is fetched and must define federal_action_obligation
#   and the assistance type codes; the data.gov catalog page (license evidence:
#   publisher Bureau of the Fiscal Service) is fetched best-effort.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usaspending_usda_assistance_federal_action_obligation_cents_i64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
PROV_DIR="$DOWNLOAD_DIR/provenance"
MARK_DIR="$DOWNLOAD_DIR/.validated"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/resources.tsv"
PARSER="$RECIPE_DIR/scripts/usasp.py"
API_URL="https://api.usaspending.gov/api/v2/bulk_download/list_monthly_files/"
DICT_URL="https://api.usaspending.gov/api/v2/references/data_dictionary/"
DATAGOV_URL="https://catalog.data.gov/dataset/usaspending-gov-federal-award-subaward-and-account-data"
AGENCY_ID=14   # USAspending toptier agency id of the Department of Agriculture (code 012)
MAX_ATTEMPTS=4

mkdir -p "$DOWNLOAD_DIR" "$META_DIR" "$PROV_DIR" "$MARK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

fetch_small() {
  local url="$1" out="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 180 --max-filesize 20000000 --output "$out.part" "$url" < /dev/null
  mv "$out.part" "$out"
}

fetch_small "$DICT_URL" "$META_DIR/data_dictionary.json"
python3 -I - "$META_DIR/data_dictionary.json" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1], "rb"))["document"]
rows = {r[0]: r for r in doc["rows"]}
fao, at = rows.get("FederalActionObligation"), rows.get("AssistanceType")
if not fao or "obligation, de-obligation" not in (fao[1] or "") or "federal_action_obligation" not in json.dumps(fao):
    sys.exit("FATAL: data dictionary lacks the federal_action_obligation definition")
dom = at[4] if at else ""
for code in ("02 = block grant", "06 = direct payment", "07 = direct loan",
             "08 = guaranteed/insured loan", "09 = insurance", "11 = other"):
    if code not in (dom or ""):
        sys.exit("FATAL: data dictionary AssistanceType domain lacks %r" % code)
print("data_dictionary_ok=1 definition=%r" % fao[1])
PY

if curl --fail --silent --show-error --location --max-time 120 --max-filesize 5000000 \
     --output "$META_DIR/datagov_catalog.html" "$DATAGOV_URL" < /dev/null \
   && grep -q "Bureau of the Fiscal Service" "$META_DIR/datagov_catalog.html"; then
  echo "datagov_publisher_ok=1 (Bureau of the Fiscal Service, Department of the Treasury)"
else
  echo "WARNING: data.gov catalog page not fetched or publisher string missing (license evidence is informational)"
fi

resolve_fy() {  # fy -> prints url<TAB>name<TAB>updated_date
  local fy="$1" out="$META_DIR/list_monthly_files_FY$1.json"
  curl --fail --silent --show-error --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
    --max-filesize 1000000 -X POST -H 'Content-Type: application/json' \
    --data "{\"agency\":$AGENCY_ID,\"fiscal_year\":$fy,\"type\":\"assistance\"}" \
    --output "$out.part" "$API_URL" < /dev/null
  mv "$out.part" "$out"
  python3 -I "$PARSER" resolve --json "$out" --fy "$fy"
}

fetch_fy() {
  local fy="$1" attempt info url name updated hinfo status size etag lastmod
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    info="$(resolve_fy "$fy")"
    IFS=$'\t' read -r url name updated <<< "$info"
    curl --fail --silent --show-error --location --head --retry 5 --retry-delay 5 --retry-all-errors \
      --max-time 60 --dump-header "$META_DIR/head_FY$fy.txt" --output /dev/null "$url" < /dev/null
    hinfo="$(python3 -I "$PARSER" parse-head --headers "$META_DIR/head_FY$fy.txt")"
    IFS=$'\t' read -r status size etag lastmod <<< "$hinfo"
    echo "FY$fy attempt=$attempt name=$name api_updated=$updated size=$size etag=$etag last_modified='$lastmod'"
    local out="$DOWNLOAD_DIR/$name" part="$DOWNLOAD_DIR/$name.part" mark="$MARK_DIR/$name.ok"
    local want_mark="$name:$size:$etag"
    if [ -f "$out" ] && [ -f "$mark" ] && [ -f "$PROV_DIR/FY$fy.json" ] \
       && [ "$(cat "$mark")" = "$want_mark" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ]; then
      echo "cache_hit FY$fy $name bytes=$size"
      return 0
    fi
    rm -f "$mark" "$out" "$part"
    echo "downloading $url expected_bytes=$size"
    # Whole-file transfer (server refuses ranges); curl's own retries restart from zero.
    if ! curl --fail --location --silent --show-error \
         --retry 3 --retry-delay 10 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 \
         --output "$part" "$url" < /dev/null; then
      echo "FY$fy attempt $attempt: transfer failed"
      rm -f "$part"; sleep 15; continue
    fi
    local got
    got="$(wc -c < "$part" | tr -d ' ')"
    if [ "$got" != "$size" ]; then
      echo "FY$fy attempt $attempt: size $got != served $size"
      rm -f "$part"; sleep 15; continue
    fi
    if ! python3 -I "$PARSER" validate-zip --fy "$fy" --zip "$part" --name "$name" --size "$size" \
         --etag "$etag" --last-modified "$lastmod" --updated-date "$updated" \
         --fetched-at "$(date -Is)" --out "$PROV_DIR/FY$fy.json.new" < /dev/null; then
      echo "FY$fy attempt $attempt: semantic validation failed"
      rm -f "$part" "$PROV_DIR/FY$fy.json.new"; sleep 15; continue
    fi
    # Drop any older regeneration of this fiscal year before accepting the new one.
    local old
    for old in "$DOWNLOAD_DIR"/FY"$fy"_012_Assistance_Full_*.zip; do
      [ -e "$old" ] || continue
      [ "$old" = "$out" ] && continue
      echo "removing superseded archive ${old##*/}"
      rm -f "$old" "$MARK_DIR/${old##*/}.ok"
    done
    mv "$part" "$out"
    mv "$PROV_DIR/FY$fy.json.new" "$PROV_DIR/FY$fy.json"
    printf '%s' "$want_mark" > "$mark"
    return 0
  done
  echo "FATAL: FY$fy failed after $MAX_ATTEMPTS attempts" >&2
  exit 1
}

count=0
total=0
exec 3< "$RESOURCES"
while IFS=$'\t' read -r fy name_pin size_pin etag_pin lm_pin <&3; do
  [ "$fy" = "fiscal_year" ] && continue
  [ -n "$fy" ] || continue
  fetch_fy "$fy"
  name="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["file_name"])' "$PROV_DIR/FY$fy.json")"
  sz="$(wc -c < "$DOWNLOAD_DIR/$name" | tr -d ' ')"
  [ "$name" = "$name_pin" ] && [ "$sz" = "$size_pin" ] || \
    echo "NOTE: FY$fy refreshed upstream: now $name ($sz bytes), authoring $name_pin ($size_pin bytes)"
  total=$((total + sz))
  count=$((count + 1))
done
exec 3<&-

if [ "$count" != "16" ]; then
  echo "FATAL: expected 16 fiscal-year archives, processed $count" >&2
  exit 1
fi
(cd "$DOWNLOAD_DIR" && sha256sum ./*.zip > SHA256SUMS)
cat "$DOWNLOAD_DIR/SHA256SUMS"
echo "archives=$count total_zip_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
