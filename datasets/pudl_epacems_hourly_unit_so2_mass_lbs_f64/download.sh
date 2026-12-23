#!/usr/bin/env bash
# Download the pinned inputs of pudl_epacems_hourly_unit_so2_mass_lbs_f64:
#   * license evidence: the PUDL v2026.12.0 pudl_parquet_datapackage.json
#     (CC-BY-4.0 at package level and on core_epacems__hourly_emissions;
#     schema of the seven needed fields), pinned by SHA-256 and checked by content
#   * from s3://pudl.catalyst.coop/v2026.12.0/core_epacems__hourly_emissions.parquet
#     (4,883,852,052 B, pinned in resources.tsv; never fetched whole):
#       - the Parquet footer (HTTP range: last footer_len+8 = 16,386,233 bytes),
#         checked against the pinned SHA-256 (fixes every column-chunk offset
#         and the per-row-group year statistics)
#       - for the 2,827 row groups whose year statistics intersect 2018..2025,
#         only seven column chunks (plant_id_epa, emissions_unit_id_epa, year,
#         operating_datetime_utc, so2_mass_lbs, so2_mass_measurement_code,
#         heat_content_mmbtu), fetched as 8,395 byte spans (chunks closer than
#         16 KiB are merged into one range): 513,982,337 bytes. Every response
#         must be 206 with the pinned ETag, Content-Range start-end/object size
#         and the exact span length (scripts/cems.py accept).
#     Spans are fetched in batches of 100 per curl process (connection reuse,
#     per-transfer header dumps). Re-runs skip spans already present with the
#     right length. After all spans are present every chunk is decoded and the
#     content semantically validated (scripts/cems.py check) before the
#     download is marked complete.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pudl_epacems_hourly_unit_so2_mass_lbs_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CHUNK_DIR="$DOWNLOAD_DIR/chunks"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
BASE="https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop"
DATAPACKAGE_URL="$BASE/v2026.12.0/pudl_parquet_datapackage.json"
DATAPACKAGE_SHA256="cc7f821b6e6d306e35f1b6d988ee088787c824933732eb7803f4690c7ca804ed"
UA="openzl-public-datasets-pudl-epacems/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/cems.py"
BATCH=100
MAX_ROUNDS=6

mkdir -p "$DOWNLOAD_DIR/license" "$CHUNK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_cemspq.py"

# ---- license evidence -------------------------------------------------------------
DP="$DOWNLOAD_DIR/license/pudl_parquet_datapackage.json"
if [ ! -f "$DP" ] || [ "$(sha256sum "$DP" | cut -d' ' -f1)" != "$DATAPACKAGE_SHA256" ]; then
  rm -f "$DP.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 600 --max-filesize 20000000 --user-agent "$UA" --output "$DP.part" "$DATAPACKAGE_URL"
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
r = res.get("core_epacems__hourly_emissions")
if r is None or not cc_by(r.get("licenses")):
    raise SystemExit("datapackage: core_epacems__hourly_emissions missing or not CC-BY-4.0")
if r.get("path") != "core_epacems__hourly_emissions.parquet":
    raise SystemExit(f"datapackage: unexpected resource path {r.get('path')!r}")
fields = {f["name"]: f for f in r["schema"]["fields"]}
for name, typ in (("plant_id_epa", "integer"), ("emissions_unit_id_epa", "string"), ("year", "integer"),
                  ("operating_datetime_utc", "datetime"), ("so2_mass_lbs", "number"),
                  ("so2_mass_measurement_code", "string"), ("heat_content_mmbtu", "number")):
    if fields.get(name, {}).get("type") != typ:
        raise SystemExit(f"datapackage: field {name} is not {typ}")
if "pounds" not in fields["so2_mass_lbs"].get("description", ""):
    raise SystemExit("datapackage: so2_mass_lbs description no longer says pounds")
if "Measured" not in fields["so2_mass_measurement_code"].get("constraints", {}).get("enum", []):
    raise SystemExit("datapackage: so2_mass_measurement_code enum lacks 'Measured'")
pk = r["schema"].get("primaryKey")
if pk != ["plant_id_epa", "emissions_unit_id_epa", "operating_datetime_utc"]:
    raise SystemExit(f"datapackage: unexpected primary key {pk}")
print(f"license_validation=ok license=CC-BY-4.0 pudl_version={d.get('version')} created={d.get('created')}")
PY

# ---- footer --------------------------------------------------------------------------
read -r key size etag flen fsha nrows nrg ylo yhi nsel selrows nspans sbytes < <(grep -v '^#' "$RESOURCES_TSV" | grep -v '^$' | head -n 1)
url="$BASE/$key"
mark="$DOWNLOAD_DIR/.complete"
stamp="$key $etag $fsha $ylo $yhi $sbytes"
if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$CHUNK_DIR" "$mark"; mkdir -p "$CHUNK_DIR"; fi
if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ]; then
  echo "cache_hit $key"
  echo "[$(date -Is)] download done dataset=$DATASET_ID (cached)"
  exit 0
fi
rm -f "$mark"
# liveness / pin check: one-byte range GET must carry the pinned ETag and object size
probe_hdr="$(curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
  --range 0-0 --user-agent "$UA" --dump-header - --output /dev/null "$url" | tr -d '\r')"
p_etag="$(awk 'tolower($1)=="etag:"{print $2}' <<< "$probe_hdr" | tail -n 1 | tr -d '"')"
p_total="$(awk 'tolower($1)=="content-range:"{print $3}' <<< "$probe_hdr" | tail -n 1 | sed 's#.*/##')"
if [ "$p_etag" != "$etag" ] || [ "$p_total" != "$size" ]; then
  echo "ERROR: object changed: ETag '$p_etag' size '$p_total' (pinned '$etag' / $size)"; exit 1
fi
footer="$CHUNK_DIR/footer.bin"
if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
  fstart=$((size - flen - 8)); fend=$((size - 1))
  printf 'footer.bin\t%s\t%s\t%s\n' "$fstart" "$fend" "$((flen + 8))" > "$CHUNK_DIR/footer.batch"
  rm -f "$footer.part" "$footer.hdr"
  curl --fail --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --range "$fstart-$fend" --user-agent "$UA" \
    --dump-header "$footer.hdr" --output "$footer.part" "$url" || true
  $PY accept "$CHUNK_DIR/footer.batch" "$CHUNK_DIR" "$etag" "$size"
  rm -f "$CHUNK_DIR/footer.batch"
fi
if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
  echo "ERROR: footer missing or sha256 differs from pinned $fsha"; rm -f "$footer"; exit 1
fi

# ---- column-chunk spans ---------------------------------------------------------------
plan="$($PY plan "$RESOURCES_TSV" "$CHUNK_DIR")"
total_spans="$(wc -l <<< "$plan")"
if [ "$total_spans" != "$nspans" ]; then echo "ERROR: plan has $total_spans spans, pinned $nspans"; exit 1; fi
WORK="$CHUNK_DIR/.batches"
for round in $(seq 1 "$MAX_ROUNDS"); do
  rm -rf "$WORK"; mkdir -p "$WORK"
  missing=0
  while IFS=$'\t' read -r name start end len; do
    dest="$CHUNK_DIR/$name"
    if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$len" ]; then continue; fi
    printf '%s\t%s\t%s\t%s\n' "$name" "$start" "$end" "$len" >> "$WORK/b$((missing / BATCH)).tsv"
    missing=$((missing + 1))
  done <<< "$plan"
  echo "[$(date -Is)] round $round: missing_spans=$missing of $total_spans"
  if [ "$missing" = 0 ]; then break; fi
  nb=0
  for b in "$WORK"/b*.tsv; do
    cfg="${b%.tsv}.cfg"
    : > "$cfg"
    first=1
    while IFS=$'\t' read -r name start end len; do
      if [ "$first" = 0 ]; then echo "next" >> "$cfg"; fi
      first=0
      {
        echo "url = \"$url\""
        echo "range = \"$start-$end\""
        echo "output = \"$CHUNK_DIR/$name.part\""
        echo "dump-header = \"$CHUNK_DIR/$name.hdr\""
        echo "fail"; echo "silent"; echo "show-error"
        echo "retry = 5"; echo "retry-delay = 5"; echo "retry-all-errors"
        echo "speed-limit = 1024"; echo "speed-time = 120"
        echo "max-filesize = $((len + 1))"
        echo "user-agent = \"$UA\""
      } >> "$cfg"
    done < "$b"
    curl --config "$cfg" || echo "curl batch $(basename "$b") exited $? (validated per span below)"
    $PY accept "$b" "$CHUNK_DIR" "$etag" "$size" > "$WORK/accept.out"
    nb=$((nb + 1))
    if [ $((nb % 10)) = 0 ]; then echo "[$(date -Is)] round $round batch $nb: $(cat "$WORK/accept.out")"; fi
  done
done
rm -rf "$WORK"
left="$(while IFS=$'\t' read -r name start end len; do
  f="$CHUNK_DIR/$name"; if [ ! -f "$f" ] || [ "$(stat -c %s "$f")" != "$len" ]; then echo "$name"; fi
done <<< "$plan" | wc -l)"
if [ "$left" != 0 ]; then echo "ERROR: $left spans still missing after $MAX_ROUNDS rounds; re-run to resume"; exit 1; fi
echo "[$(date -Is)] all $total_spans spans present ($(du -sb "$CHUNK_DIR" | cut -f1) B in chunks/); decoding for validation"
if ! $PY check "$RESOURCES_TSV" "$CHUNK_DIR"; then
  echo "ERROR: decode validation failed; removing spans so the next run refetches them"
  find "$CHUNK_DIR" -name 'rg*.bin' -delete
  exit 1
fi
echo "$stamp" > "$mark"
echo "[$(date -Is)] download done dataset=$DATASET_ID row_groups=$nsel rows=$selrows spans=$nspans span_bytes=$sbytes footer_bytes=$((flen + 8))"
