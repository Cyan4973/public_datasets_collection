#!/usr/bin/env bash
# Fetch the 2104 pinned THEMIS-A L1 FBK daily CDFs (every third day,
# 2007-08-01..2024-12-31) from the UC Berkeley SSL THEMIS server, plus the
# license evidence, and validate every file semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="themis_ssl_fbk_l1_scm1_filterbank_amplitude_codes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
NASA_LICENSE_URL="https://science.data.nasa.gov/about/license"
DATACITE_URL="https://api.datacite.org/dois/10.48322/ed7r-tt72"
SPASE_URL="https://spase-metadata.org/NASA/NumericalData/THEMIS/A/FBK/PT4S"
USER_AGENT="openzl-public-datasets-themis-fbk/1.0"
PARALLEL=6

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/days" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/themis_fbk.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led
#    missions), DataCite record of the THEMIS-A FBK DOI (cc0-1.0), and its
#    SPASE record (CC0 for all public NASA Heliophysics data products).
fetch_small() {
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 300 --max-filesize 20000000 --user-agent "$USER_AGENT" \
    --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}
fetch_small "$NASA_LICENSE_URL" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
fetch_small "$DATACITE_URL" "$DOWNLOAD_DIR/license/datacite_10.48322_ed7r-tt72.json"
fetch_small "$SPASE_URL" "$DOWNLOAD_DIR/license/spase_themis_a_fbk_pt4s.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html" \
  "$DOWNLOAD_DIR/license/datacite_10.48322_ed7r-tt72.json" \
  "$DOWNLOAD_DIR/license/spase_themis_a_fbk_pt4s.html"

# 2. Liveness: one-byte range GET of the first pinned file.
first_date="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f1)"
first_url="https://themis.ssl.berkeley.edu/data/themis/tha/l1/fbk/${first_date:0:4}/tha_l1_fbk_${first_date}_v01.cdf"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$first_url" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $first_url returned HTTP $code"

# 3. Daily files: resumable curl per file (size, ETag and CDF magic checked
#    before the .part file is renamed), PARALLEL at a time.
total="$(($(wc -l < "$RECIPE_DIR/sources.tsv") - 1))"
echo "fetching $total daily files ($PARALLEL in parallel)"
export FBK_DAYS_DIR="$DOWNLOAD_DIR/days" FBK_USER_AGENT="$USER_AGENT"
set +e
tail -n +2 "$RECIPE_DIR/sources.tsv" | cut -f1-3 | tr '\t' '\n' \
  | xargs -d '\n' -n 3 -P "$PARALLEL" bash "$RECIPE_DIR/scripts/fetch_day.sh"
status=$?
set -e
have="$(find "$DOWNLOAD_DIR/days" -name 'tha_l1_fbk_*_v01.cdf' -type f | wc -l)"
echo "daily files present: $have / $total (xargs status $status)"
[ "$status" = 0 ] && [ "$have" = "$total" ] || die "some daily files failed; re-run download.sh to resume"

# 4. Semantic validation of every file: pinned size (and SHA-256 once
#    pinned), CDF identity attributes, tha_fb2/tha_fb1 CDF_UINT1 [6]
#    uncompressed, header-block alignment, srcchar[9] == 'scm1', band centres,
#    first record time inside the UTC day (or up to 2 h before it). Writes
#    download_inventory.json (per-file SHA-256).
"${TOOL[@]}" inventory --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
