#!/usr/bin/env bash
# Download the AADT attribute of every non-null section in the 52 pinned
# FHWA HPMS_FULL_<ST>_2023 hosted feature layers on geo.dot.gov.
#
# Paging: objectid keyset pagination (where ... AND objectid > last,
# orderByFields=objectid, 10,000 rows per request via maxRecordCountFactor=5).
# objectid is the unique OID, so no rows can be skipped or duplicated; the
# per-state total is checked against the pinned returnCountOnly value in
# states.tsv. Pages are stored gzip-compressed as served (Accept-Encoding:
# gzip) and each page is validated (JSON, no error object, exact attribute
# set, strictly increasing objectid, datayear 2023, expected stateid, aadt
# type) before it is kept. Re-runs resume from the last valid page.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fhwa_hpms2023_road_section_aadt_u32"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DL_DIR/meta"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/hpms_aadt.py"
STATES="$RECIPE_DIR/states.tsv"
BASE="https://geo.dot.gov/server/rest/services/Hosted"
NTAD_XML_URL="https://transtats.bts.gov/NTADmetadata/USDOT_BTS_NTAD_HPMS_2023.xml"
UA="openzl-public-datasets-hpms-aadt/1.0"
OUT_FIELDS="objectid,routeid,beginpoint,endpoint,aadt,datayear,stateid"

mkdir -p "$DL_DIR" "$META_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # small metadata request: url out [curl -G args...]
  local url="$1" out="$2"; shift 2
  curl --globoff --fail --silent --show-error --location \
    --retry 8 --retry-delay 5 --retry-all-errors --max-time 300 \
    --user-agent "$UA" --output "$out.part" "$@" "$url"
  mv "$out.part" "$out"
}

where_for() {  # aadt_field_type
  if [[ "$1" == "string" ]]; then
    printf "%s" "aadt IS NOT NULL AND aadt <> 'NULL' AND aadt <> ''"
  else
    printf "%s" "aadt IS NOT NULL"
  fi
}

count_query() {  # service where out -> prints count
  local svc="$1" where="$2" out="$3" attempt n
  for attempt in 1 2 3 4 5 6; do
    if small_get "$BASE/$svc/FeatureServer/0/query" "$out" -G \
         --data-urlencode "where=$where" -d returnCountOnly=true -d f=json; then
      if n="$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); c=d["count"]; assert type(c) is int; print(c)' "$out" 2>/dev/null)"; then
        printf "%s" "$n"
        return 0
      fi
    fi
    echo "count retry svc=$svc attempt=$attempt" >&2
    sleep $((attempt * 10))
  done
  echo "count query failed svc=$svc where=$where" >&2
  return 1
}

# 1. Discovery + license metadata (small).
small_get "$BASE?f=json" "$META_DIR/hosted_services.json"
small_get "$NTAD_XML_URL" "$META_DIR/USDOT_BTS_NTAD_HPMS_2023.xml"
while IFS=$'\t' read -r st fips svc item typ total expected zeros dups <&3; do
  [[ "$st" == "state" ]] && continue
  small_get "$BASE/$svc/FeatureServer/0?f=json" "$META_DIR/${svc}_layer.json"
done 3< "$STATES"
python3 -I "$HELPER" meta --states "$STATES" --meta-dir "$META_DIR"

# 2. Per-state keyset paging.
grand_rows=0
grand_bytes=0
while IFS=$'\t' read -r st fips svc item typ total expected zeros dups <&3; do
  [[ "$st" == "state" ]] && continue
  sdir="$DL_DIR/$st"
  mkdir -p "$sdir"
  if [[ -s "$sdir/complete.json" ]]; then
    rows="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["rows"])' "$sdir/complete.json")"
    [[ "$rows" == "$expected" ]] || { echo "$st: complete.json rows=$rows != pinned $expected" >&2; exit 1; }
    bytes="$(du -sb "$sdir" | cut -f1)"
    echo "$st: cached complete rows=$rows bytes=$bytes"
    grand_rows=$((grand_rows + rows)); grand_bytes=$((grand_bytes + bytes))
    continue
  fi
  where="$(where_for "$typ")"
  live_total="$(count_query "$svc" "1=1" "$sdir/count_total.json")"
  live_nonnull="$(count_query "$svc" "$where" "$sdir/count_nonnull.json")"
  if [[ "$live_total" != "$total" || "$live_nonnull" != "$expected" ]]; then
    echo "$st: upstream changed: total=$live_total (pinned $total) nonnull=$live_nonnull (pinned $expected)" >&2
    exit 1
  fi

  # Resume: re-validate existing pages in order; drop the first bad one and the rest.
  last=0; rows=0; i=0; done_flag=0
  while [[ -f "$sdir/$(printf 'page_%05d.json.gz' "$i")" ]]; do
    f="$sdir/$(printf 'page_%05d.json.gz' "$i")"
    if out="$(python3 -I "$HELPER" page "$f" "$last" "$typ" "$fips" 2>/dev/null)"; then
      read -r n l ex <<< "$out"
      rows=$((rows + n)); last="$l"; i=$((i + 1))
      if [[ "$n" -eq 0 ]] || { [[ "$n" -lt 10000 ]] && [[ "$ex" -eq 0 ]]; }; then done_flag=1; break; fi
    else
      echo "$st: dropping invalid cached page $(basename "$f") and later pages"
      j="$i"
      while [[ -f "$sdir/$(printf 'page_%05d.json.gz' "$j")" ]]; do rm -f "$sdir/$(printf 'page_%05d.json.gz' "$j")"; j=$((j + 1)); done
      break
    fi
  done
  if [[ "$i" -gt 0 ]]; then echo "$st: resume after $i cached pages rows=$rows last_oid=$last"; fi

  while [[ "$done_flag" -eq 0 ]]; do
    f="$sdir/$(printf 'page_%05d.json.gz' "$i")"
    ok=0
    for attempt in 1 2 3 4 5 6 7 8; do
      rc=0
      curl --globoff --fail --silent --show-error --location \
        --retry 8 --retry-delay 5 --retry-all-errors --max-time 600 \
        --user-agent "$UA" -H 'Accept-Encoding: gzip' --output "$f.part" -G \
        --data-urlencode "where=$where AND objectid > $last" \
        -d "outFields=$OUT_FIELDS" -d returnGeometry=false \
        -d orderByFields=objectid -d resultRecordCount=10000 -d maxRecordCountFactor=5 \
        -d f=json "$BASE/$svc/FeatureServer/0/query" || rc=$?
      if [[ "$rc" -eq 0 ]] && out="$(python3 -I "$HELPER" page "$f.part" "$last" "$typ" "$fips")"; then
        ok=1; break
      fi
      echo "$st: page $i attempt $attempt failed (curl rc=$rc)" >&2
      rm -f "$f.part"
      sleep $((attempt * 15))
    done
    [[ "$ok" -eq 1 ]] || { echo "$st: page $i failed after retries" >&2; exit 1; }
    mv "$f.part" "$f"
    read -r n l ex <<< "$out"
    rows=$((rows + n)); i=$((i + 1))
    if [[ "$n" -gt 0 ]]; then last="$l"; fi
    if (( i % 20 == 0 )); then echo "$st: pages=$i rows=$rows last_oid=$last"; fi
    if [[ "$n" -eq 0 ]] || { [[ "$n" -lt 10000 ]] && [[ "$ex" -eq 0 ]]; }; then done_flag=1; fi
    (( rows <= expected )) || { echo "$st: fetched $rows rows > pinned $expected" >&2; exit 1; }
  done

  if [[ "$rows" != "$expected" ]]; then
    echo "$st: fetched $rows rows != pinned $expected; deleting pages for a clean retry" >&2
    rm -f "$sdir"/page_*.json.gz
    exit 1
  fi
  printf '{"state":"%s","service":"%s","service_item_id":"%s","rows":%s,"pages":%s,"last_objectid":%s,"completed":"%s"}\n' \
    "$st" "$svc" "$item" "$rows" "$i" "$last" "$(date -Is)" > "$sdir/complete.json"
  bytes="$(du -sb "$sdir" | cut -f1)"
  echo "$st: complete rows=$rows pages=$i bytes=$bytes"
  grand_rows=$((grand_rows + rows)); grand_bytes=$((grand_bytes + bytes))
done 3< "$STATES"

[[ "$grand_rows" -eq 10085088 ]] || { echo "unexpected grand total rows=$grand_rows (expected 10085088)" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID states=52 rows=$grand_rows page_bytes=$grand_bytes"
