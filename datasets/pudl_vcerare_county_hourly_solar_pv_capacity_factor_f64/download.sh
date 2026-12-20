#!/usr/bin/env bash
# Download the pinned inputs of pudl_vcerare_county_hourly_solar_pv_capacity_factor_f64:
#   * license evidence: the PUDL v2026.12.0 pudl_parquet_datapackage.json
#     (CC-BY-4.0 at package level and on out_vcerare__hourly_available_capacity_factor,
#     VCE attribution text, schema of the six needed fields), pinned by SHA-256
#     and checked by content
#   * from s3://pudl.catalyst.coop/v2026.12.0/out_vcerare__hourly_available_capacity_factor.parquet
#     (3,960,276,429 B, pinned in resources.tsv):
#       - the Parquet footer (HTTP range: last footer_len+8 bytes), checked
#         against the pinned SHA-256 (fixes row count, 3,002 row groups,
#         report_year statistics and every column-chunk offset)
#       - only six column chunks (report_year, hour_of_year, state, place_name,
#         county_id_fips, capacity_factor_solar_pv) of the 274 row groups whose
#         report_year statistics cover 2023 (row groups 2455..2728, two of them
#         shared with 2022/2024 and filtered per row in build): 1,644 ranges,
#         118,664,209 bytes; each range response must carry the pinned ETag and
#         object size and the exact total_compressed_size length
#     The 3.96 GB object is never fetched whole. After all chunks are present
#     every one is decoded and the content is semantically validated
#     (scripts/vce.py check) before the download is marked complete.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pudl_vcerare_county_hourly_solar_pv_capacity_factor_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CHUNK_DIR="$DOWNLOAD_DIR/chunks"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
BASE="https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop"
DATAPACKAGE_URL="$BASE/v2026.12.0/pudl_parquet_datapackage.json"
DATAPACKAGE_SHA256="cc7f821b6e6d306e35f1b6d988ee088787c824933732eb7803f4690c7ca804ed"
UA="openzl-public-datasets-pudl-vcerare/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/vce.py"

mkdir -p "$DOWNLOAD_DIR/license" "$CHUNK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_vcepq.py"

# ---- license evidence -------------------------------------------------------------
DP="$DOWNLOAD_DIR/license/pudl_parquet_datapackage.json"
if [ ! -f "$DP" ] || [ "$(sha256sum "$DP" | cut -d' ' -f1)" != "$DATAPACKAGE_SHA256" ]; then
  rm -f "$DP.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize 20000000 --user-agent "$UA" \
    --output "$DP.part" "$DATAPACKAGE_URL"
  got="$(sha256sum "$DP.part" | cut -d' ' -f1)"
  if [ "$got" != "$DATAPACKAGE_SHA256" ]; then
    echo "ERROR: datapackage sha256 $got != pinned $DATAPACKAGE_SHA256"; rm -f "$DP.part"; exit 1
  fi
  mv "$DP.part" "$DP"
fi
python3 -I - "$DP" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
def cc_by(lics):
    return any(l.get("name") == "CC-BY-4.0" and "creativecommons.org/licenses/by/4.0" in l.get("path", "") for l in lics or [])
if d.get("name") != "pudl" or not cc_by(d.get("licenses")):
    raise SystemExit("datapackage: package is not pudl under CC-BY-4.0")
res = {r["name"]: r for r in d.get("resources", [])}
r = res.get("out_vcerare__hourly_available_capacity_factor")
if r is None or not cc_by(r.get("licenses")):
    raise SystemExit("datapackage: out_vcerare__hourly_available_capacity_factor missing or not CC-BY-4.0")
if r.get("path") != "out_vcerare__hourly_available_capacity_factor.parquet":
    raise SystemExit(f"datapackage: unexpected resource path {r.get('path')!r}")
desc = r.get("description", "")
if "produced by Vibrant Clean Energy" not in desc or "(CC-BY-4.0)" not in desc:
    raise SystemExit("datapackage: VCE CC-BY-4.0 statement missing from the resource description")
fields = {f["name"]: f for f in r["schema"]["fields"]}
for name, typ in (("report_year", "integer"), ("hour_of_year", "integer"), ("state", "string"),
                  ("place_name", "string"), ("county_id_fips", "string"), ("capacity_factor_solar_pv", "number")):
    if fields.get(name, {}).get("type") != typ:
        raise SystemExit(f"datapackage: field {name} is not {typ}")
if "solar PV" not in fields["capacity_factor_solar_pv"].get("description", ""):
    raise SystemExit("datapackage: capacity_factor_solar_pv description changed")
pk = r["schema"].get("primaryKey")
if pk != ["state", "place_name", "datetime_utc"]:
    raise SystemExit(f"datapackage: unexpected primary key {pk}")
print(f"license_validation=ok license=CC-BY-4.0 pudl_version={d.get('version')} created={d.get('created')}")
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
    echo "ERROR: $url ETag '$got_etag' != pinned '$etag'"
    rm -f "$dest.part"; return 1
  fi
  if [ "$got_total" != "$osize" ]; then
    echo "ERROR: $url object size '$got_total' != pinned '$osize'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_len" != "$len" ]; then
    echo "ERROR: $url range $rng returned $got_len bytes, expected $len"; rm -f "$dest.part"; return 1
  fi
  mv "$dest.part" "$dest"
}

# ---- footer + column chunks -----------------------------------------------------------
read -r key size etag flen fsha nrows nrg year nsel cbytes < <(grep -v '^#' "$RESOURCES_TSV" | grep -v '^$' | head -n 1)
mark="$DOWNLOAD_DIR/.complete"
stamp="$key $etag $fsha $year $nsel $cbytes"
if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$CHUNK_DIR" "$mark"; mkdir -p "$CHUNK_DIR"; fi
if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ]; then
  echo "cache_hit $key"
  echo "[$(date -Is)] download done dataset=$DATASET_ID (cached)"
  exit 0
fi
rm -f "$mark"
url="$BASE/$key"
# liveness / pin check: one-byte range GET must return the pinned ETag and object size
probe="$DOWNLOAD_DIR/.probe"
range_get "$url" "0-0" "$probe" 1 "$etag" "$size"
if [ "$(head -c 1 "$probe")" != "P" ]; then echo "ERROR: object does not start with PAR1"; exit 1; fi
rm -f "$probe"
footer="$CHUNK_DIR/footer.bin"
if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
  range_get "$url" "$((size - flen - 8))-$((size - 1))" "$footer" "$((flen + 8))" "$etag" "$size"
fi
if [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
  echo "ERROR: footer sha256 differs from pinned $fsha"; rm -f "$footer"; exit 1
fi
plan="$($PY plan "$RESOURCES_TSV" "$CHUNK_DIR")"
n=0
skipped=0
while IFS=$'\t' read -r name start end len; do
  dest="$CHUNK_DIR/$name"
  if [ -f "$dest" ] && [ "$(wc -c < "$dest")" = "$len" ]; then skipped=$((skipped + 1)); continue; fi
  range_get "$url" "$start-$end" "$dest" "$len" "$etag" "$size"
  n=$((n + 1))
  if [ $((n % 200)) = 0 ]; then echo "[$(date -Is)] fetched_chunks=$n (already present: $skipped)"; fi
done <<< "$plan"
echo "[$(date -Is)] all chunks present: fetched=$n already_present=$skipped; decoding for validation"
# check removes only the chunks of row groups that fail to decode
$PY check "$RESOURCES_TSV" "$CHUNK_DIR"
echo "$stamp" > "$mark"
echo "[$(date -Is)] download done dataset=$DATASET_ID rows=$nrows row_groups=$nrg selected=$nsel year=$year chunk_bytes=$cbytes footer_bytes=$((flen + 8))"
