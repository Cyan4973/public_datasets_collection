#!/usr/bin/env bash
# Smithsonian Open Access 3D (s3://smithsonian-open-access/3d/), MeshSmith
# 150k-face glTF derivatives: uint32 triangle index buffers.
#
# Acquires only what selection.tsv pins (144 packages, resolved by discover.sh):
#  1. AWS Open Data registry entry (license statement "License: CC0").
#  2. Per package (scripts/fetch_package.sh, OA_JOBS in parallel): the
#     '*-150k-4096-high.gltf' JSON and scene.svx.json (each checked against the
#     pinned size and S3 ETag = MD5), then ONE HTTP range GET of exactly the
#     index bufferView bytes of the shared .bin (206, Content-Range total and
#     ETag must equal the pinned .bin size/ETag). Whole .bin/.glb files are
#     never fetched.
#  3. The 28 EDAN metadata bucket files metadata/edan/<unit>/<hh>.txt (27 of
#     nmnhmammals, 1 of nmnhherps) that
#     hold the packages' catalogue records (~225 MB), for per-package CC0.
#  4. scripts/check_download.py: re-derives every index view from the .gltf,
#     checks spans (count % 3 == 0, max index < POSITION count) and per-package
#     CC0 (metadata_usage + the 3d_package media entry); writes license_check.tsv.
# Resumable: finished packages carry packages/<uuid>/ok and are skipped.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) BASE="$DATA_DIR" ;; *) BASE="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="smithsonian_oa3d_meshsmith_gltf_triangle_index_u32"
DL="$BASE/downloads/$DATASET_ID"
LOG_DIR="$BASE/logs/$DATASET_ID"
OA_BASE="https://smithsonian-open-access.s3-us-west-2.amazonaws.com"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/smithsonian-open-access.yaml"
UA="openzl-public-datasets-oa3d/1.0"
JOBS="${OA_JOBS:-6}"
mkdir -p "$DL/packages" "$DL/edan" "$DL/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID jobs=$JOBS"

# 1) License statement of the bucket.
curl -fsS --retry 5 --max-time 120 --user-agent "$UA" -o "$DL/license/smithsonian-open-access.yaml.part" "$REGISTRY_URL"
for phrase in "License: CC0" "arn:aws:s3:::smithsonian-open-access" "2.8 million CC0 interdisciplinary 2-D and 3-D images"; do
  grep -qF "$phrase" "$DL/license/smithsonian-open-access.yaml.part" || { echo "registry entry lacks: $phrase" >&2; exit 1; }
done
mv "$DL/license/smithsonian-open-access.yaml.part" "$DL/license/smithsonian-open-access.yaml"
echo "registry license statement OK"

# 2) Pinned packages: gltf + svx + index span.
export OA_DL="$DL" OA_BASE OA_UA="$UA"
npkg=$(( $(wc -l < "$RECIPE_DIR/selection.tsv") - 1 ))
echo "fetching $npkg packages with $JOBS workers"
rc=0
# columns: 1 uuid 7 gltf_name 8 gltf_etag 9 gltf_size 10 svx_etag 11 svx_size
#          12 bin_name 13 bin_etag 14 bin_size 15 index_offset 16 index_length
tail -n +2 "$RECIPE_DIR/selection.tsv" | cut -f1,7,8,9,10,11,12,13,14,15,16 | tr '\t' '\n' \
  | xargs -d '\n' -n 11 -P "$JOBS" bash "$RECIPE_DIR/scripts/fetch_package.sh" || rc=$?
if (( rc != 0 )); then
  echo "some packages failed (xargs rc=$rc); re-run download.sh to resume" >&2
  exit 1
fi
nok=$(ls "$DL"/packages/*/ok 2>/dev/null | wc -l)
(( nok == npkg )) || { echo "only $nok of $npkg packages complete" >&2; exit 1; }
echo "packages OK: $nok"

# 3) EDAN metadata bucket files for per-package CC0 (updated weekly upstream,
#    so not pinned by ETag; fetched whole each time they are missing).
for ub in $(tail -n +2 "$RECIPE_DIR/selection.tsv" | awk -F'\t' '{print $19"/"$3}' | sort -u); do
  [[ "$ub" =~ ^nmnh[a-z]+/[0-9a-f]{2}$ ]] || { echo "bad metadata bucket $ub" >&2; exit 1; }
  b="${ub#*/}"
  mkdir -p "$DL/edan/${ub%/*}"
  t="$DL/edan/$ub.txt"
  [[ -s "$t" ]] && continue
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$t.part"
    if curl -fsS --retry 5 --retry-delay 5 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
         -D "$t.hdr" -o "$t.part" "$OA_BASE/metadata/edan/$ub.txt"; then
      clen="$(tr -d '\r' < "$t.hdr" | awk 'tolower($1)=="content-length:" {print $2}' | tail -1)"
      etag="$(tr -d '\r' < "$t.hdr" | awk 'tolower($1)=="etag:" {print $2}' | tail -1)"
      if [[ -s "$t.part" && "$(stat -c %s "$t.part")" == "$clen" && "$(head -c 7 "$t.part")" == '{"id":"' ]]; then
        mv "$t.part" "$t"; echo "edan bucket $ub: $clen bytes etag $etag"; ok=1; rm -f "$t.hdr"; break
      fi
    fi
    sleep $((5 * attempt))
  done
  (( ok == 1 )) || { echo "unable to fetch EDAN bucket $ub" >&2; exit 1; }
done

# 4) Semantic + license check.
python3 -I -B "$RECIPE_DIR/scripts/check_download.py" "$RECIPE_DIR" "$DL"
du -sb "$DL" | awk '{print "download dir bytes:", $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
