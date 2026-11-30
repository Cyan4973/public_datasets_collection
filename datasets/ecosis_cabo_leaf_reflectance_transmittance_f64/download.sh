#!/usr/bin/env bash
# Download the two pinned EcoSIS CSVs (reflectance, transmittance) of
# "CABO 2018-2019 Leaf-Level Spectra v2" (doi:10.21232/58kApoRy) plus the
# package records that carry the license grant. abs_spec.csv is NOT fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ecosis_cabo_leaf_reflectance_transmittance_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ecosis-cabo/1.0"

PACKAGE_ID="a12286ac-929f-4e3e-9b9c-517e10fe4087"
PACKAGE_NAME="cabo-2018-2019-leaf-level-spectra-v2"
ECOSIS_API_URL="https://ecosis.org/api/package/$PACKAGE_NAME"
CKAN_API_URL="https://data.ecosis.org/api/3/action/package_show?id=$PACKAGE_ID"
RES_BASE="https://data.ecosis.org/dataset/$PACKAGE_ID/resource"
REF_URL="$RES_BASE/a8f5093c-4383-40ad-85ae-4ad0d7a22eff/download/ref_spec.csv"
TRANS_URL="$RES_BASE/6e1dc4ab-be82-4ab4-8824-10468ce6bd04/download/trans_spec.csv"
REF_BYTES=72722132
TRANS_BYTES=72302197
# EcoSIS/CKAN publish no checksum (resource "hash" is empty). The SHA-256
# values below were pinned from the first driver download (2026-11-30); when
# empty the observed digest is logged and written to SHA256SUMS.observed.
REF_SHA256="1955178b2a1854eb21f49b28baf3674866128495079ca3bf93169c413588ee55"
TRANS_SHA256="830eb6c03e404cee3b45d202cb01d4bdcb710d70cf5ba867dabc6111e4bb7112"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() {
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# 1. Package records: license grant, DOI, and resource identity.
fetch_small "$ECOSIS_API_URL" "$DOWNLOAD_DIR/ecosis_package.json"
fetch_small "$CKAN_API_URL" "$DOWNLOAD_DIR/ckan_package_show.json"
python3 -I - "$DOWNLOAD_DIR/ecosis_package.json" "$DOWNLOAD_DIR/ckan_package_show.json" \
  "$REF_URL" "$TRANS_URL" "$REF_BYTES" "$TRANS_BYTES" <<'PY'
import json, sys
eco = json.load(open(sys.argv[1], encoding="utf-8"))
ckan = json.load(open(sys.argv[2], encoding="utf-8"))
ref_url, trans_url, ref_bytes, trans_bytes = sys.argv[3], sys.argv[4], int(sys.argv[5]), int(sys.argv[6])
e = eco["ecosis"]
assert e["package_name"] == "cabo-2018-2019-leaf-level-spectra-v2", e["package_name"]
assert e["license"] == "Creative Commons Attribution", e["license"]
assert e["doi"] == "10.21232/58kApoRy", e["doi"]
assert eco.get("Instrument Model") == ["hr-1024i"], eco.get("Instrument Model")
assert eco.get("Foreoptic Type") == ["integrating sphere"], eco.get("Foreoptic Type")
urls = {r["name"]: r["url"] for r in e["resources"]}
assert urls.get("ref_spec.csv") == ref_url and urls.get("trans_spec.csv") == trans_url, urls
r = ckan["result"]
assert ckan.get("success") is True
assert r["license_id"] == "cc-by" and r["isopen"] is True, (r["license_id"], r["isopen"])
sizes = {x["name"]: x["size"] for x in r["resources"]}
assert sizes.get("ref_spec.csv") == ref_bytes and sizes.get("trans_spec.csv") == trans_bytes, sizes
print(f"package_ok license={e['license']!r} ckan_license_id={r['license_id']} doi={e['doi']} "
      f"instrument={eco['Instrument Model'][0]} foreoptic={eco['Foreoptic Type'][0]}")
PY

# 2. The two spectra CSVs (resumable, stall-bounded).
fetch_big() {
  local url="$1" out="$2" expected_bytes="$3" expected_sha="$4" series="$5"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$expected_bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit path=$out"
  else
    [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$out.part"
    echo "downloading url=$url expected_bytes=$expected_bytes"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$url"
    mv "$out.part" "$out"
  fi
  local actual
  actual="$(wc -c < "$out" | tr -d ' ')"
  if [ "$actual" != "$expected_bytes" ]; then
    echo "FATAL: size mismatch for $out: expected=$expected_bytes actual=$actual" >&2
    rm -f "$out"
    exit 1
  fi
  local sha
  sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ -n "$expected_sha" ]; then
    if [ "$sha" != "$expected_sha" ]; then
      echo "FATAL: SHA-256 mismatch for $out: expected=$expected_sha actual=$sha" >&2
      exit 1
    fi
    echo "sha256_ok file=$(basename "$out") sha256=$sha"
  else
    echo "sha256_unpinned file=$(basename "$out") observed=$sha"
    printf '%s  %s\n' "$sha" "$(basename "$out")" >> "$DOWNLOAD_DIR/SHA256SUMS.observed"
  fi
  python3 -I "$RECIPE_DIR/scripts/cabo_spectra.py" validate --csv "$out" --series "$series"
}

rm -f "$DOWNLOAD_DIR/SHA256SUMS.observed"
fetch_big "$REF_URL" "$DOWNLOAD_DIR/ref_spec.csv" "$REF_BYTES" "$REF_SHA256" leaf_reflectance_f64
fetch_big "$TRANS_URL" "$DOWNLOAD_DIR/trans_spec.csv" "$TRANS_BYTES" "$TRANS_SHA256" leaf_transmittance_f64

echo "[$(date -Is)] download done dataset=$DATASET_ID"
