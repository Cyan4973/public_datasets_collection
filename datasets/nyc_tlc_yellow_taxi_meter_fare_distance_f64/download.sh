#!/usr/bin/env bash
# Download the pinned inputs of nyc_tlc_yellow_taxi_meter_fare_distance_f64:
#   * license evidence: NYC Local Law 11 of 2012 (Open Data Law, Admin. Code
#     §23-502(d)) as published by the City, and the NYC Open Data portal
#     metadata of the TLC "2023 Yellow Taxi Trip Data" (4b4i-vvec) and
#     "2024 Yellow Taxi Trip Data" (rwwi-khbc) datasets
#   * for each of the 18 pinned TLC monthly yellow-taxi Parquet files in
#     resources.tsv (yellow_tripdata_2023-07 .. 2024-12, the CloudFront
#     distribution behind https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page):
#       - the Parquet footer (HTTP range: last footer_len+8 bytes), checked
#         against the pinned SHA-256
#       - only the fare_amount and trip_distance column chunks of every row
#         group, HTTP ranges derived from the footer, each checked against the
#         footer's total_compressed_size
#     The 48-64 MB files are never fetched whole (~150 MB of ranges in total).
#     Every range response must carry the pinned object ETag and total size
#     (Content-Range), so a republished/re-schemaed upstream file is rejected
#     loudly. Each month is then fully decoded and validated
#     (scripts/tlc.py check-month) before it is marked complete.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nyc_tlc_yellow_taxi_meter_fare_distance_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
BASE_URL="https://d37ci6vzurychx.cloudfront.net/trip-data"
LL11_URL="https://cityofnewyork.github.io/opendatatsm/LocalLaw11of2012.html"
SOCRATA_2023_URL="https://data.cityofnewyork.us/api/views/4b4i-vvec.json"
SOCRATA_2024_URL="https://data.cityofnewyork.us/api/views/rwwi-khbc.json"
UA="openzl-public-datasets-nyc-tlc/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/tlc.py"

mkdir -p "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

echo "self-test (the ERROR lines below come from deliberate rejection cases):"
python3 -I -B "$RECIPE_DIR/scripts/selftest_tlc.py"

# ---- license evidence -------------------------------------------------------------
fetch_small() {  # url dest
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}
LL11="$DOWNLOAD_DIR/license/LocalLaw11of2012.html"
S23="$DOWNLOAD_DIR/license/socrata_4b4i-vvec.json"
S24="$DOWNLOAD_DIR/license/socrata_rwwi-khbc.json"
fetch_small "$LL11_URL" "$LL11"
fetch_small "$SOCRATA_2023_URL" "$S23"
fetch_small "$SOCRATA_2024_URL" "$S24"
python3 -I - "$LL11" "$S23" "$S24" <<'PY'
import html, json, re, sys
raw = open(sys.argv[1], encoding="utf-8", errors="replace").read()
text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", raw)).split())
need = "Such public data sets shall be made available without any registration requirement, license requirement or restrictions on their use"
if need not in text:
    raise SystemExit("Local Law 11 page no longer contains the §23-502(d) sentence")
for path, year in ((sys.argv[2], "2023"), (sys.argv[3], "2024")):
    d = json.load(open(path, encoding="utf-8"))
    if d.get("name") != f"{year} Yellow Taxi Trip Data":
        raise SystemExit(f"{path}: dataset name {d.get('name')!r} is not '{year} Yellow Taxi Trip Data'")
    if d.get("attribution") != "Taxi and Limousine Commission (TLC)":
        raise SystemExit(f"{path}: attribution {d.get('attribution')!r} is not TLC")
print("license_validation=ok basis='NYC Open Data Law §23-502(d)' portal_datasets=4b4i-vvec,rwwi-khbc attribution=TLC")
PY

# ---- ranged GET with ETag / object-size pinning ------------------------------------
range_get() {  # url range dest expected_len etag object_size
  local url="$1" rng="$2" dest="$3" len="$4" etag="$5" osize="$6" hdr="$3.hdr"
  rm -f "$dest.part" "$hdr"
  curl --fail --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize $((len + 1)) \
    --range "$rng" --user-agent "$UA" --dump-header "$hdr" --output "$dest.part" "$url"
  local got_etag got_total got_len
  got_etag="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="etag:"{print $2}' | tail -n 1 | tr -d '"')"
  got_total="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{print $3}' | tail -n 1 | sed 's#.*/##')"
  got_len="$(wc -c < "$dest.part")"
  rm -f "$hdr"
  if [ "$got_etag" != "$etag" ]; then
    echo "ERROR: $url ETag '$got_etag' != pinned '$etag' (file republished? re-pin with discover.sh)"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_total" != "$osize" ]; then
    echo "ERROR: $url object size '$got_total' != pinned '$osize'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_len" != "$len" ]; then
    echo "ERROR: $url range $rng returned $got_len bytes, expected $len"; rm -f "$dest.part"; return 1
  fi
  mv "$dest.part" "$dest"
}

# ---- per-month footer + column chunks -----------------------------------------------
months=0
bytes=0
while IFS=$'\t' read -r month size etag flen fsha nrows nrg fare_b dist_b; do
  case "$month" in ''|'#'*) continue ;; esac
  months=$((months + 1))
  bytes=$((bytes + fare_b + dist_b + flen + 8))
  mdir="$DOWNLOAD_DIR/$month"
  mark="$mdir/.complete"
  stamp="$month $etag $fsha $fare_b $dist_b"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$mdir"; fi
  if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ]; then
    echo "cache_hit $month"
    continue
  fi
  rm -f "$mark"
  mkdir -p "$mdir"
  url="$BASE_URL/yellow_tripdata_$month.parquet"
  footer="$mdir/footer.bin"
  if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    range_get "$url" "$((size - flen - 8))-$((size - 1))" "$footer" "$((flen + 8))" "$etag" "$size"
  fi
  if [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    echo "ERROR: $month footer sha256 differs from pinned $fsha"; rm -f "$footer"; exit 1
  fi
  plan="$($PY plan "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$month")"
  n=0
  while IFS=$'\t' read -r name start end len; do
    dest="$mdir/$name"
    if [ -f "$dest" ] && [ "$(wc -c < "$dest")" = "$len" ]; then continue; fi
    range_get "$url" "$start-$end" "$dest" "$len" "$etag" "$size"
    n=$((n + 1))
  done <<< "$plan"
  if ! $PY check-month "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$month"; then
    echo "ERROR: $month failed decode validation; removing its column chunks"
    find "$mdir" -name '*.rg*.bin' -delete
    exit 1
  fi
  echo "$stamp" > "$mark"
  echo "[$(date -Is)] month=$month fetched_chunks=$n chunk_bytes=$((fare_b + dist_b))"
done < "$RESOURCES_TSV"

if [ "$months" != "18" ]; then
  echo "ERROR: resources.tsv lists $months months, expected 18"; exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID months=$months pinned_range_bytes=$bytes"
