#!/usr/bin/env bash
# Fetch the 96 pinned HRRR Zarr float16 analysis fields (2 m TMP and 2 m SPFH,
# 12Z on the 1st and 15th of Dec/Jan/Feb, winters 2016/17 .. 2023/24 = 48 dates)
# from the public University of Utah bucket s3://hrrrzarr by anonymous HTTPS.
# Per field (scripts/plan.tsv row): S3 ListObjectsV2 of the array prefix, whose
# 'name size md5' digest must equal the pinned sha256; the .zarray, which must be
# exactly '<f2' [1059,1799] chunks [150,150] blosc lz4 clevel 9 shuffle 1; and all
# 96 chunk objects '0.0' .. '7.11', each of which must match its listed size and
# MD5 (ETag). Each completed field is then fully decoded (Blosc1 + LZ4 +
# byte-unshuffle) and its values range-checked. A missing chunk is never
# replaced with the zarr fill value: the run fails and can be resumed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mesowest_hrrrzarr_sfc_anl_2m_temperature_f16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/scripts/plan.tsv"
PARSER="$RECIPE_DIR/scripts/hrrrzarr.py"
BASE="https://hrrrzarr.s3.amazonaws.com"
UA="openzl-public-datasets-hrrrzarr-download/1.0"
CURL_COMMON=(-fsS --retry 10 --retry-delay 5 --retry-connrefused --connect-timeout 30
             --speed-limit 1024 --speed-time 60 --user-agent "$UA")

mkdir -p "$DL/check" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

level_of() {
  case "$1" in
    tmp_2m_anl_f16) echo "2m_above_ground/TMP" ;;
    spfh_2m_anl_f16) echo "2m_above_ground/SPFH" ;;
    *) echo "unknown series $1" >&2; return 1 ;;
  esac
}

# Liveness: one-byte range GET of the first planned chunk object.
read -r first_date first_series < <(awk -F'\t' 'NR==2{print $1, $2}' "$PLAN")
lv="$(level_of "$first_series")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" \
  "$BASE/sfc/$first_date/${first_date}_12z_anl.zarr/$lv/$lv/0.0" \
  || { echo "hrrrzarr bucket not reachable" >&2; exit 1; }

n=0
failed=0
while IFS=$'\t' read -r d s nch nbytes digest; do
  [[ "$d" == "date" || -z "$d" ]] && continue
  n=$((n + 1))
  [[ "$d" < "20240601" ]] || { echo "plan date $d is not in the float16 era" >&2; exit 1; }
  lv="$(level_of "$s")"
  prefix="sfc/$d/${d}_12z_anl.zarr/$lv/$lv/"
  fdir="$DL/$s/$d"
  mkdir -p "$fdir/chunks"

  # 1) Listing: must reproduce the pinned digest (upstream unchanged).
  have=""
  [[ -s "$fdir/listing.tsv" ]] && have="$(sha256sum "$fdir/listing.tsv" | awk '{print $1}')"
  if [[ "$have" != "$digest" ]]; then
    if ! curl "${CURL_COMMON[@]}" -o "$fdir/list.xml.part" "$BASE/?list-type=2&max-keys=1000&prefix=$prefix"; then
      echo "FAILED listing $s $d"; rm -f "$fdir/list.xml.part"; failed=$((failed + 1)); continue
    fi
    mv "$fdir/list.xml.part" "$fdir/list.xml"
    read -r got gotn gotb < <(python3 -I "$PARSER" listing "$fdir/list.xml" "$fdir/listing.tsv" "$prefix")
    if [[ "$got" != "$digest" || "$gotn" != "$nch" || "$gotb" != "$nbytes" ]]; then
      echo "listing for $s $d changed upstream: digest=$got chunks=$gotn bytes=$gotb (pinned $digest $nch $nbytes)" >&2
      exit 1
    fi
  fi

  # 2) .zarray: exact pinned metadata, MD5 as listed.
  zmd5="$(awk -F'\t' '$1==".zarray"{print $3}' "$fdir/listing.tsv")"
  if [[ ! -s "$fdir/.zarray" || "$(md5sum "$fdir/.zarray" | awk '{print $1}')" != "$zmd5" ]]; then
    if ! curl "${CURL_COMMON[@]}" -o "$fdir/.zarray.part" "$BASE/${prefix}.zarray"; then
      echo "FAILED zarray $s $d"; rm -f "$fdir/.zarray.part"; failed=$((failed + 1)); continue
    fi
    mv "$fdir/.zarray.part" "$fdir/.zarray"
  fi
  [[ "$(md5sum "$fdir/.zarray" | awk '{print $1}')" == "$zmd5" ]] || { echo ".zarray md5 mismatch $s $d" >&2; exit 1; }
  python3 -I "$PARSER" check-zarray "$fdir/.zarray" || { echo ".zarray metadata changed for $s $d" >&2; exit 1; }

  # 3) Chunk objects: fetch absent or invalid ones (parallel, connection reuse).
  ok=0
  for attempt in 1 2 3 4; do
    mapfile -t bad < <(python3 -I "$PARSER" validate-chunks "$fdir/listing.tsv" "$fdir/chunks")
    if [[ ${#bad[@]} -eq 0 ]]; then ok=1; break; fi
    [[ $attempt -eq 4 ]] && break
    cfg="$fdir/curl.cfg"
    : > "$cfg"
    for c in "${bad[@]}"; do
      rm -f "$fdir/chunks/$c"
      printf 'url = "%s"\noutput = "%s"\n' "$BASE/$prefix$c" "$fdir/chunks/$c" >> "$cfg"
    done
    curl "${CURL_COMMON[@]}" --parallel --parallel-max 8 -K "$cfg" \
      || echo "  curl reported errors attempt=$attempt $s $d (${#bad[@]} chunk(s) requested)"
    rm -f "$cfg"
    [[ $attempt -gt 1 ]] && sleep $((attempt * 5))
  done
  if [[ $ok -ne 1 ]]; then
    echo "FAILED chunks $s $d: ${#bad[@]} chunk(s) missing or invalid: ${bad[*]:0:12}"
    failed=$((failed + 1)); continue
  fi

  # 4) Semantic validation: full decode and value-domain check.
  if ! python3 -I "$PARSER" check-field "$fdir/listing.tsv" "$fdir/chunks" "$s" > "$DL/check/${s}_$d.json"; then
    echo "semantic check failed for $s $d" >&2
    rm -f "$DL/check/${s}_$d.json"; exit 1
  fi
  echo "ok $s $d $(python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]));print("min=%s max=%s distinct=%d fill=%s top=%s" % (d["min"],d["max"],d["distinct_codes"],d["fill_fraction"],d["top_fraction"]))' "$DL/check/${s}_$d.json")"
done < "$PLAN"

if [[ $failed -gt 0 ]]; then
  echo "[$(date -Is)] $failed field(s) failed; re-run download.sh to resume" >&2
  exit 1
fi
[[ $n -eq 96 ]] || { echo "plan has $n fields, expected 96" >&2; exit 1; }
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID fields=$n bytes_on_disk=$total_bytes"
