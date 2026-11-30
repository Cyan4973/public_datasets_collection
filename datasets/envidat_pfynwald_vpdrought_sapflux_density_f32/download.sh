#!/usr/bin/env bash
# Fetch the two pinned yearly zips of the EnviDat package
# "Pfynwald VPDrought experiment sap flow parameter"
# (DOI 10.16904/envidat.750, CC BY 4.0) plus the package metadata.
# Each zip is checked against its pinned size and S3 MD5 ETag, its central
# directory against the pinned member table, and every needed member is
# inflated once in full so zipfile verifies the CRC32.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="envidat_pfynwald_vpdrought_sapflux_density_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

# The CKAN package slug is historical ("...-stem-radius-changes-treenet") but
# the package is the sap-flow one (title and DOI checked below).
PACKAGE_URL="https://www.envidat.ch/api/action/package_show?id=pfynwald-vpdrought-experiment-stem-radius-changes-treenet"
RES_BASE="https://www.envidat.ch/dataset/a9e439e5-827a-40a7-956c-1a05699e6adc/resource"
UA="openzl-public-datasets-envidat-pfynwald-sapflow/1.0"

# year  resource_id  size_bytes  md5 (S3 ETag, single-part)  sha256 ("-" until first verified run)
RESOURCES=(
  "2024 6a0cd3b8-8e29-4b85-9296-86196808fd32 53546175 5941dd038e035f7afce6db77aaea109c -"
  "2025 455662d6-f0b7-4ea8-8cb6-d31eb714952e 53424631 7bef31a2d7061e3b33093d69d0eb6487 -"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
  --retry-all-errors --connect-timeout 60 --user-agent "$UA")

# 1. Package metadata: license, DOI and title must be unchanged, and both
#    resources must still be listed with the pinned names, URLs and sizes.
"${CURL[@]}" --max-time 120 --output "$DOWNLOAD_DIR/package_show.json.part" "$PACKAGE_URL"
mv "$DOWNLOAD_DIR/package_show.json.part" "$DOWNLOAD_DIR/package_show.json"
python3 -I - "$DOWNLOAD_DIR/package_show.json" "$RES_BASE" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1], encoding="utf-8"))
base = sys.argv[2]
if not doc.get("success"):
    sys.exit("package_show returned success=false")
r = doc["result"]
if r.get("license_id") != "cc-by" or r.get("doi") != "10.16904/envidat.750":
    sys.exit(f"package license/doi changed: {r.get('license_id')!r} {r.get('doi')!r}")
if "sap flow" not in r.get("title", ""):
    sys.exit(f"unexpected package title {r.get('title')!r}")
res = {x.get("name"): x for x in r.get("resources", [])}
want = {
    "pfynwald_vpdrought_sapflow_10Minutes_2024.zip": ("6a0cd3b8-8e29-4b85-9296-86196808fd32", 53546175),
    "pfynwald_vpdrought_sapflow_10Minutes_2025.zip": ("455662d6-f0b7-4ea8-8cb6-d31eb714952e", 53424631),
}
for name, (rid, size) in want.items():
    x = res.get(name)
    if x is None or x.get("id") != rid or int(x.get("size") or 0) != size:
        sys.exit(f"resource {name} missing, re-identified or resized: {x and (x.get('id'), x.get('size'))}")
    if not x.get("url", "").startswith(f"{base}/{rid}/download/"):
        sys.exit(f"resource {name} url changed: {x.get('url')}")
print(f"package title={r['title']!r} license_id={r['license_id']} doi={r['doi']} resources={sorted(res)}")
PY

# 2. The two yearly zips (resumable; envidat 302-redirects to a fresh signed
#    S3 URL on every request, so a resumed curl re-resolves it). The URL path
#    uses the lowercase file name exactly as package_show lists it; the local
#    file keeps the resource name (capital M).
for entry in "${RESOURCES[@]}"; do
  read -r year rid size md5 sha <<<"$entry"
  name="pfynwald_vpdrought_sapflow_10Minutes_${year}.zip"
  target="$DOWNLOAD_DIR/$name"
  url="$RES_BASE/$rid/download/pfynwald_vpdrought_sapflow_10minutes_${year}.zip"
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size" ]] \
    && [[ "$(md5sum "$target" | awk '{print $1}')" == "$md5" ]]; then
    echo "cache_hit $name bytes=$size md5=$md5"
  else
    rm -f "$target"
    if [[ -s "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    "${CURL[@]}" -C - --speed-limit 1024 --speed-time 120 --output "$target.part" "$url"
    actual_size="$(stat -c %s "$target.part")"
    actual_md5="$(md5sum "$target.part" | awk '{print $1}')"
    if [[ "$actual_size" != "$size" || "$actual_md5" != "$md5" ]]; then
      echo "pinned zip changed: $name size=$actual_size md5=$actual_md5 (expected $size $md5)" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
    echo "fetched $name bytes=$size md5=$md5"
  fi
  actual_sha="$(sha256sum "$target" | awk '{print $1}')"
  if [[ "$sha" != "-" && "$actual_sha" != "$sha" ]]; then
    echo "sha256 mismatch for $name: $actual_sha != $sha" >&2
    exit 1
  fi
  echo "sha256 $name $actual_sha"
  python3 -I "$RECIPE_DIR/scripts/check_zip.py" "$target" "$year"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID"
