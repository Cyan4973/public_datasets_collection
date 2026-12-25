#!/usr/bin/env bash
# Fetch, for each of the 12 pinned ESMF conservative weight files in
# s3://noaa-nws-global-pds/fix/mom6/20250128/, only (a) the 2044-byte netCDF
# classic header and (b) the byte range of variable S (big-endian NC_DOUBLE,
# the last variable in every file). Every request carries If-Match with the
# pinned S3 ETag, so the bytes come from exactly the listed object version.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_nws_global_fix_mom6_tripole_esmf_conservative_weight_f64"
BUCKET_URL="https://noaa-nws-global-pds.s3.amazonaws.com"
NODD_YAML_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-gfs-bdp-pds.yaml"
GW_DOC_URL="https://global-workflow.readthedocs.io/en/latest/user_guide/aws_cluster_build.html"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/esmf_weights.py"
UA="openzl-public-datasets-esmf-weights/1.0"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 "$RECIPE_DIR/scripts/ncclassic.py"

# --- rights evidence (small text documents) ---------------------------------
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 -A "$UA" -o "$DL/noaa-gfs-bdp-pds.yaml.part" "$NODD_YAML_URL"
mv "$DL/noaa-gfs-bdp-pds.yaml.part" "$DL/noaa-gfs-bdp-pds.yaml"
grep -q "NOAA data disseminated through NODD are open to the public and can be used as desired" "$DL/noaa-gfs-bdp-pds.yaml" \
  || { echo "FATAL: NODD license statement not found in registry YAML" >&2; exit 1; }
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 -A "$UA" -o "$DL/global_workflow_aws_cluster_build.html.part" "$GW_DOC_URL"
mv "$DL/global_workflow_aws_cluster_build.html.part" "$DL/global_workflow_aws_cluster_build.html"
grep -q "s3://noaa-nws-global-pds" "$DL/global_workflow_aws_cluster_build.html" \
  || { echo "FATAL: global-workflow AWS guide no longer references s3://noaa-nws-global-pds" >&2; exit 1; }
echo "rights_evidence_ok"

# --- per-file header + S range ----------------------------------------------
fetch_range() {  # url etag start end out ; writes exactly the range or fails
  local url="$1" etag="$2" start="$3" end="$4" out="$5"
  local want=$(( end - start + 1 ))
  local part="$out.part" chunk="$out.chunk" attempt=0 have code
  [ -f "$part" ] || : > "$part"
  while :; do
    have=$(stat -c %s "$part")
    if [ "$have" -gt "$want" ]; then echo "part larger than range, restarting: $part"; : > "$part"; have=0; fi
    [ "$have" -eq "$want" ] && break
    attempt=$(( attempt + 1 ))
    if [ "$attempt" -gt 40 ]; then echo "FATAL: too many attempts for $url" >&2; return 1; fi
    rm -f "$chunk"
    code=$(curl -sS -L -A "$UA" -H "If-Match: \"$etag\"" \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      -r "$(( start + have ))-$end" -o "$chunk" -w '%{http_code}' "$url" || true)
    if [ "$code" = "206" ] && [ -f "$chunk" ]; then
      cat "$chunk" >> "$part"
    elif [ "$code" = "412" ]; then
      echo "FATAL: ETag precondition failed (object changed) for $url" >&2; return 1
    else
      echo "retry attempt=$attempt http_code=$code have=$have/$want url=$url"
      sleep 5
    fi
  done
  rm -f "$chunk"
  mv "$part" "$out"
}

total=0
while IFS=$'\t' read -r name key size etag hbytes hsha n_a n_b n_s s_begin s_sha; do
  [ "$name" = "name" ] && continue
  url="$BUCKET_URL/$key"
  hdr="$DL/$name.conserve.header.bin"
  pay="$DL/$name.conserve.S.be.bin"
  if [ ! -f "$hdr" ] || [ "$(stat -c %s "$hdr")" != "$hbytes" ]; then
    rm -f "$hdr"
    fetch_range "$url" "$etag" 0 $(( hbytes - 1 )) "$hdr"
  fi
  python3 "$TOOL" check-header --name "$name" --path "$hdr"
  s_len=$(( 8 * n_s ))
  if [ "$(( s_begin + s_len ))" != "$size" ]; then echo "FATAL: pinned S range does not end at object size for $name" >&2; exit 1; fi
  if [ -f "$pay" ] && [ "$(stat -c %s "$pay")" != "$s_len" ]; then rm -f "$pay"; fi
  if [ ! -f "$pay" ]; then
    echo "fetching name=$name range=$s_begin-$(( size - 1 )) bytes=$s_len"
    fetch_range "$url" "$etag" "$s_begin" $(( size - 1 )) "$pay"
  fi
  python3 "$TOOL" check-payload --name "$name" --path "$pay"
  total=$(( total + s_len + hbytes ))
done < "$RECIPE_DIR/scripts/resources.tsv"

echo "payload_bytes_total=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
