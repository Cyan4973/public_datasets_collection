#!/usr/bin/env bash
# Fetch the pinned MVK DCP-rev hourly water-surface-elevation records
# (2016-2025, unit=SI) from the public USACE CWMS Data API: one curl request per
# location in locations.tsv, validated and paced. Resumable: re-running skips
# responses that already validate.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usace_cwms_mvk_hourly_water_surface_elevation_m_f64"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets-usace-cwms-mvk-elev/1.0"

# 1. Rights evidence: 17 U.S.C. 105 (U.S. Government works are not copyrighted).
#    usace.army.mil policy pages answer 403 to scripted clients, so the statute
#    text itself is fetched and checked.
RIGHTS_URL="https://www.law.cornell.edu/uscode/text/17/105"
RIGHTS_FILE="$DOWNLOAD_DIR/usc_17_105.html"
if [[ ! -s "$RIGHTS_FILE" ]]; then
  curl --fail --silent --show-error --location --retry 4 --retry-delay 5 \
    --max-time 180 --max-filesize 5000000 --user-agent "$UA" \
    --output "$RIGHTS_FILE.part" "$RIGHTS_URL"
  mv "$RIGHTS_FILE.part" "$RIGHTS_FILE"
fi
python3 -I - "$RIGHTS_FILE" <<'PY'
import html, re, sys
from pathlib import Path
t = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
t = re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", t))).lower()
needle = "copyright protection under this title is not available for any work of the united states government"
if needle not in t:
    raise SystemExit("17 U.S.C. 105 statement not found")
print("rights_validation=ok")
PY

# 2. Catalog snapshot (provenance only): every pinned series must still exist.
CATALOG_FILE="$DOWNLOAD_DIR/catalog_timeseries_mvk_dcp_rev_elev.json"
curl --fail --silent --show-error --retry 4 --retry-delay 10 --max-time 300 \
  --user-agent "$UA" -H 'Accept: application/json;version=2' -G \
  --data-urlencode 'office=MVK' \
  --data-urlencode 'like=^[^.]+\.Elev\.Inst\.1Hour\.0\.DCP-rev$' \
  --data-urlencode 'page-size=5000' \
  --output "$CATALOG_FILE.part" \
  'https://cwms-data.usace.army.mil/cwms-data/catalog/TIMESERIES'
mv "$CATALOG_FILE.part" "$CATALOG_FILE"
python3 -I - "$CATALOG_FILE" "$RECIPE_DIR/locations.tsv" <<'PY'
import json, sys
cat = json.load(open(sys.argv[1], encoding="utf-8"))
names = {e["name"] for e in cat["entries"] if e.get("office") == "MVK"}
rows = [l.split("\t") for l in open(sys.argv[2], encoding="utf-8").read().splitlines()[1:] if l.strip()]
missing = [r[1] for r in rows if r[1] not in names]
print(f"catalog_entries={len(cat['entries'])} pinned={len(rows)} missing_from_catalog={len(missing)}")
if len(missing) > max(2, len(rows) // 50):
    raise SystemExit(f"pinned series missing from catalog: {missing}")
PY

# 3. One request per pinned location, then whole-set validation + inventory.
python3 -I "$RECIPE_DIR/scripts/cwms.py" fetch \
  --locations "$RECIPE_DIR/locations.tsv" --download-dir "$DOWNLOAD_DIR"
python3 -I "$RECIPE_DIR/scripts/cwms.py" validate \
  --locations "$RECIPE_DIR/locations.tsv" --download-dir "$DOWNLOAD_DIR"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
