#!/usr/bin/env bash
# Fetch the pinned USGS water-year-2023 15-minute turbidity (63680, FNU) series,
# one keyless OGC API request per site, paced >= 5 s between request starts,
# retrying HTTP 429/5xx with exponential backoff. Resumable: re-running skips
# sites whose stored payload already validated.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_waterdata_iv_turbidity_decifnu_u16"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

echo "[$(date -Is)] download start dataset=$DATASET_ID"

RIGHTS_URL="https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits"
RIGHTS_FILE="$DOWNLOAD_DIR/usgs_copyrights_and_credits.html"
if [[ ! -s "$RIGHTS_FILE" ]]; then
  curl --fail --silent --show-error --location --retry 4 --retry-delay 5 \
    --max-time 180 --max-filesize 5000000 \
    --user-agent "openzl-public-datasets-usgs-iv-turbidity-u16/1.0" \
    --output "$RIGHTS_FILE.part" "$RIGHTS_URL"
  mv "$RIGHTS_FILE.part" "$RIGHTS_FILE"
fi
python3 -I - "$RIGHTS_FILE" <<'PY'
import html, re, sys
from pathlib import Path
text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
text = re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))).lower()
needle = "usgs-authored or produced data and information are considered to be in the u.s. public domain"
if needle not in text:
    raise SystemExit("official USGS public-domain statement not found")
print("rights_validation=ok")
PY

python3 -I "$RECIPE_DIR/scripts/iv.py" fetch \
  --sites "$RECIPE_DIR/sites.tsv" --download-dir "$DOWNLOAD_DIR"
python3 -I "$RECIPE_DIR/scripts/iv.py" validate \
  --sites "$RECIPE_DIR/sites.tsv" --download-dir "$DOWNLOAD_DIR"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
