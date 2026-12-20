#!/usr/bin/env bash
# Fetch the 31 PPTA DR3 combined per-pulsar TOA files (toas_and_parameters/all/*.tim)
# from the CSIRO Data Access Portal, part 1 of 2 (collection 59423, csiro:59374).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="csiro_ppta_dr3_pulsar_toa_frac_day_f64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TABLE="$RECIPE_DIR/scripts/tim_files.tsv"
DAP="https://data.csiro.au/dap/ws/v2/collections/59423"
README_ID=65419687
README_BYTES=1136
UA="openzl-public-datasets-ppta-dr3/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Collection metadata: licence, access and DOI evidence (small JSON, refetched each run).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 180 --user-agent "$UA" -H 'Accept: application/json' \
  --output "$DOWNLOAD_DIR/collection_59423.json.part" "$DAP"
mv "$DOWNLOAD_DIR/collection_59423.json.part" "$DOWNLOAD_DIR/collection_59423.json"
python3 -I - "$DOWNLOAD_DIR/collection_59423.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
checks = {
    "dataCollectionId": d.get("dataCollectionId") == 59423,
    "pid": d.get("id", {}).get("identifier") == "csiro:59374",
    "title": "Parkes Pulsar Timing Array Third Data Release (part 1 of 2)" in d.get("title", ""),
    "licence": d.get("licence") == "Creative Commons Attribution-ShareAlike 4.0 International Licence",
    "access": "available to the public" in d.get("access", ""),
    "doi": "10.25919/j4xr-wp05" in d.get("attributionStatement", ""),
}
bad = [k for k, ok in checks.items() if not ok]
if bad:
    raise SystemExit(f"collection metadata check failed: {bad}")
print(f"collection_ok licence={d['licence']!r} doi=10.25919/j4xr-wp05 published={d.get('published')}")
PY

# 2. toas_and_parameters README describing the all/dr2/uwl subsets.
readme="$DOWNLOAD_DIR/README_toas_and_parameters"
if [ ! -s "$readme" ] || [ "$(wc -c < "$readme" | tr -d ' ')" != "$README_BYTES" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 180 --user-agent "$UA" --output "$readme.part" "$DAP/data/$README_ID"
  mv "$readme.part" "$readme"
fi
[ "$(wc -c < "$readme" | tr -d ' ')" = "$README_BYTES" ] || { echo "FATAL: README size mismatch" >&2; exit 1; }
grep -q '"all" contains the .tim files and .par files for the full DR3' "$readme" \
  || { echo "FATAL: README does not describe the all/ subset" >&2; exit 1; }

# 3. The 31 per-pulsar tim files, by pinned DAP file id (stable /data/<id> endpoint,
#    not the expiring presigned S3 links).
while IFS=$'\t' read -r psr fid size sha count src; do
  case "$psr" in ''|'#'*) continue ;; esac
  out="$DOWNLOAD_DIR/$psr.tim"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $psr bytes=$size"
    continue
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$out.part"
  echo "fetch $psr id=$fid expected_bytes=$size source=$src"
  curl --fail --location --silent --show-error --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$out.part" "$DAP/data/$fid"
  actual="$(wc -c < "$out.part" | tr -d ' ')"
  if [ "$actual" != "$size" ]; then
    echo "FATAL: $psr size mismatch expected=$size actual=$actual" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
done < "$TABLE"

# 4. Semantic validation: pinned sizes/sha256, FORMAT 1 header, every TOA line has a
#    5-digit integer MJD and a 17-digit fraction at Parkes, pinned TOA counts.
python3 -I "$RECIPE_DIR/scripts/ppta_tim.py" check-download --table "$TABLE" --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
