#!/usr/bin/env bash
# Fetch the two pinned yearly zips of the EnviDat package
# "Pfynwald VPDrought experiment stem radius changes (TreeNet)"
# (DOI 10.16904/envidat.751, CC BY 4.0) plus the package metadata.
# Each zip is checked against its pinned size and S3 MD5 ETag, its central
# directory against the pinned member table, and every needed member is
# inflated once in full so zipfile verifies the CRC32.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="envidat_pfynwald_treenet_dendrometer_src_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

PACKAGE_URL="https://www.envidat.ch/api/action/package_show?id=pfynwald-vpdrought-experiment-stem-radius-change-treenet"
RES_BASE="https://www.envidat.ch/dataset/571cf7ad-edda-4e1f-9e9d-45014c39a9e2/resource"
UA="openzl-public-datasets-envidat-pfynwald-dendrometer/1.0"

# year  resource_id  size_bytes  md5 (S3 ETag, single-part)  sha256 (pinned from the 2026-11-30 driver run)
RESOURCES=(
  "2024 425594e2-7210-49a8-82b7-1bdfc4cbaf33 61781663 32e57eed22fff5996b1a7e3f6ec1dfb0 9f666ee9a66d8ce5e5e83818276461e4169888254c14ba0b8d63dd0bf828e833"
  "2025 cea43ffe-6437-4b0e-8d58-398026cbde41 62493309 9c30c26afc40eeff1b77124622f00c85 4090ce603a00e51b66377992b0618ee77cf0a19cbf06c6564dd1e931ada20a61"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
  --retry-all-errors --connect-timeout 60 --user-agent "$UA")

# 1. Package metadata: license and DOI must be unchanged, and both resources
#    must still be listed with the pinned sizes.
"${CURL[@]}" --max-time 120 --output "$DOWNLOAD_DIR/package_show.json.part" "$PACKAGE_URL"
mv "$DOWNLOAD_DIR/package_show.json.part" "$DOWNLOAD_DIR/package_show.json"
python3 -I - "$DOWNLOAD_DIR/package_show.json" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1], encoding="utf-8"))
if not doc.get("success"):
    sys.exit("package_show returned success=false")
r = doc["result"]
if r.get("license_id") != "cc-by" or r.get("doi") != "10.16904/envidat.751":
    sys.exit(f"package license/doi changed: {r.get('license_id')!r} {r.get('doi')!r}")
sizes = {res.get("name"): int(res.get("size") or 0) for res in r.get("resources", [])}
want = {"pfynwald_vpdrought_dendrometer_2024.zip": 61781663,
        "pfynwald_vpdrought_dendrometer_2025.zip": 62493309}
for name, size in want.items():
    if sizes.get(name) != size:
        sys.exit(f"resource {name} missing or resized: {sizes.get(name)} != {size}")
print(f"package license_id={r['license_id']} doi={r['doi']} resources={sorted(sizes)}")
PY

# 2. The two yearly zips (resumable; envidat 302-redirects to a fresh signed
#    S3 URL on every request, so a resumed curl re-resolves it).
for entry in "${RESOURCES[@]}"; do
  read -r year rid size md5 sha <<<"$entry"
  name="pfynwald_vpdrought_dendrometer_${year}.zip"
  target="$DOWNLOAD_DIR/$name"
  url="$RES_BASE/$rid/download/$name"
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
