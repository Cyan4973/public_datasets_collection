#!/usr/bin/env bash
# Download the five pinned CMS NADAC annual weekly-reference CSVs (2022-2026)
# plus the data.medicaid.gov DCAT metastore (license evidence).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="medicaid_nadac_weekly_drug_unit_cost_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-nadac/1.0"
METASTORE_URL="https://data.medicaid.gov/api/1/metastore/schemas/dataset/items?show-reference-ids=false"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# year | DCAT dataset identifier | pinned downloadURL | bytes | md5 (= Akamai ETag prefix, probed 2026-12-20)
RESOURCES=(
  "2022|dfa2ab14-06c2-457a-9e36-5cb6d80f8d93|https://download.medicaid.gov/data/nadac-national-average-drug-acquisition-cost-2022.csv|113687401|b74718922d16e79b8519a608ce73a317"
  "2023|4a00010a-132b-4e4d-a611-543c9521280f|https://download.medicaid.gov/data/nadac-national-average-drug-acquisition-cost-12-27-2023.csv|118878275|8d97237d92e877c31432a3739cc65164"
  "2024|99315a95-37ac-4eee-946a-3c523b4c481e|https://download.medicaid.gov/data/nadac-national-average-drug-acquisition-cost-12-25-2024.csv|129680716|d58eea7d1741ed926c9f356e292a783c"
  "2025|f38d0706-1239-442c-a3cc-40ef1b686ac0|https://download.medicaid.gov/data/nadac-national-average-drug-acquisition-cost-12-31-2025.csv|139475442|16b8b59e6a13a9c588b841fbb8f30e30"
  "2026|fbb83258-11c7-47f5-8b18-5f8e79f7e704|https://download.medicaid.gov/data/nadac-national-average-drug-acquisition-cost-12-16-2026.csv|130862887|dac1bf0866087a65a933d8911eb6311e"
)

# 1. DCAT metastore: license evidence and URL drift report (small JSON, ~1.2 MB).
meta="$DOWNLOAD_DIR/metastore_datasets.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 300 --max-filesize 20000000 --user-agent "$UA" \
  --output "$meta.part" "$METASTORE_URL"
mv "$meta.part" "$meta"

ids=""
for r in "${RESOURCES[@]}"; do IFS='|' read -r y id url size md5 <<<"$r"; ids="$ids $y=$id=$url"; done
python3 -I - "$meta" $ids <<'PY'
import json, sys
items = json.load(open(sys.argv[1], encoding="utf-8"))
by_id = {it.get("identifier"): it for it in items}
for spec in sys.argv[2:]:
    year, ident, url = spec.split("=", 2)
    it = by_id.get(ident)
    if it is None:
        raise SystemExit(f"metastore lacks NADAC {year} dataset {ident}")
    title = it.get("title", "")
    if "NADAC" not in title or year not in title:
        raise SystemExit(f"metastore {ident}: unexpected title {title!r}")
    lic = it.get("license", "")
    if "usa.gov/publicdomain/label/1.0" not in lic and "usa.gov/government-works" not in lic:
        raise SystemExit(f"metastore {ident}: license {lic!r} is not a US public-domain marker")
    if it.get("accessLevel") != "public":
        raise SystemExit(f"metastore {ident}: accessLevel {it.get('accessLevel')!r}")
    cur = [d.get("data", d).get("downloadURL") for d in it.get("distribution", [])]
    drift = "" if url in cur else f" (current metastore downloadURL {cur}; pinned URL kept)"
    print(f"metastore_ok year={year} id={ident} license={lic}{drift}")
PY

# 2. Annual CSVs: resumable curl into .part, exact size + MD5, semantic validation.
for r in "${RESOURCES[@]}"; do
  IFS='|' read -r year ident url size md5 <<<"$r"
  out="$DOWNLOAD_DIR/nadac_$year.csv"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$out" "$out.part"; fi
  if [ -s "$out" ]; then
    echo "cache_hit year=$year path=$out"
  else
    echo "downloading year=$year url=$url expected_bytes=$size"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$url"
    mv "$out.part" "$out"
  fi
  actual="$(wc -c < "$out" | tr -d ' ')"
  if [ "$actual" != "$size" ]; then
    echo "FATAL: $out size $actual != pinned $size (delete it or set FORCE_DOWNLOAD=1 to refetch)" >&2
    exit 1
  fi
  got_md5="$(md5sum "$out" | cut -d' ' -f1)"
  if [ "$got_md5" != "$md5" ]; then
    echo "FATAL: $out md5 $got_md5 != pinned $md5" >&2
    exit 1
  fi
  echo "integrity_ok year=$year bytes=$actual md5=$got_md5 sha256=$(sha256sum "$out" | cut -d' ' -f1)"
  python3 -I "$RECIPE_DIR/scripts/nadac.py" validate-download --csv "$out" --year "$year" \
    --min-rows 1000000 --min-dates 48
done

echo "[$(date -Is)] download done dataset=$DATASET_ID"
