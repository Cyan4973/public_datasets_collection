#!/usr/bin/env bash
# Fetch the complete published sub-daily logged groundwater-level history
# (dateTime < 2026-12-01) of every measure pinned in measures.tsv from the
# Environment Agency Hydrology API. measures.tsv is the first 124 rows of
# discovery_selection.tsv (all 371 '-gw-logged-i-subdaily-mAOD-qualified'
# measures at EA stations with datum >= 80 m, ordered by station GUID): the
# EA service started answering HTTP 403 to this client after those 124
# measures were fetched, so the scope was frozen there (see README).
#
# Per measure: readings.csv with _projection=dateTime,value,quality (the
# projection is 7-17x faster server-side than the default view), whole
# history first, recursive date-window halving on gateway timeouts (see
# scripts/fetch_one.sh). Raw gzip bodies are kept and validated per window.
# The EA fair-use note asks bulk users to keep ideally one request in flight,
# so JOBS defaults to 1. The run stops starting new measures after
# RUN_BUDGET_S (default 5 h 20 min) and exits 1 so a re-run resumes; complete
# measures (DONE.json matching its bodies) are skipped.
# HTTP 403/429 from the API (publisher throttling) stops the whole run at once:
# no retries, remaining measures deferred. Requests are spaced by PAUSE_S
# (default 5 s).
# Also fetches the two listings (licence meta block validated, drift vs the
# pinned measure list logged).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ea_hydrology_gw_logger_head_maod_mm_i32"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
MEASURES="$RECIPE_DIR/measures.tsv"
EA="$RECIPE_DIR/scripts/ea.py"
JOBS="${JOBS:-1}"
RUN_BUDGET_S="${RUN_BUDGET_S:-19200}"
API="https://environment.data.gov.uk/hydrology/id"
UA="openzl-public-datasets-ea-gw-logger/1.0"

DISCOVERY="$RECIPE_DIR/discovery_selection.tsv"
MEASURES_SHA256="93f9216f8948fe8b60ae8b3dcbd6f93f055b8ed4f332d559f6cd73c224e226c7"
DISCOVERY_SHA256="2fc86925c74851fb977a335537b5cf2344f884965890743dd05c3d787004b66f"
if [[ "$(sha256sum "$MEASURES" | cut -d' ' -f1)" != "$MEASURES_SHA256" ]]; then
  echo "measures.tsv does not match its pinned sha256" >&2
  exit 1
fi
if [[ "$(sha256sum "$DISCOVERY" | cut -d' ' -f1)" != "$DISCOVERY_SHA256" ]]; then
  echo "discovery_selection.tsv does not match its pinned sha256" >&2
  exit 1
fi
if ! cmp -s "$MEASURES" <(head -n "$(wc -l < "$MEASURES")" "$DISCOVERY"); then
  echo "measures.tsv is not a leading prefix of discovery_selection.tsv" >&2
  exit 1
fi
mkdir -p "$DOWNLOAD_DIR/readings" "$LOG_DIR"
# Stale per-measure work dirs of interrupted runs (never complete data).
find "$DOWNLOAD_DIR/readings" -mindepth 1 -maxdepth 1 -type d -name '*.tmp' -exec rm -rf {} +
export STOP_FLAG="$DOWNLOAD_DIR/THROTTLED.flag"
rm -f "$STOP_FLAG"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
export DEADLINE_EPOCH=$(( $(date +%s) + RUN_BUDGET_S ))
echo "[$(date -Is)] download start dataset=$DATASET_ID jobs=$JOBS run_budget_s=$RUN_BUDGET_S"

small_fetch() {  # small_fetch <url> <out>
  curl --fail --silent --show-error --location --compressed \
    --retry 6 --retry-delay 20 --retry-all-errors \
    --connect-timeout 60 --max-time 900 --speed-limit 512 --speed-time 300 \
    --user-agent "$UA" --output "$2" "$1"
}

# --- Listings: licence evidence + drift report (the pin is authoritative) ---
for spec in "measures.json|$API/measures.json?observedProperty=groundwaterLevel&period=900&_limit=5000" \
            "stations.json|$API/stations.json?observedProperty=groundwaterLevel&_limit=10000"; do
  name="${spec%%|*}"; url="${spec#*|}"
  if [[ ! -s "$DOWNLOAD_DIR/$name" ]]; then
    small_fetch "$url" "$DOWNLOAD_DIR/$name.part"
    mv "$DOWNLOAD_DIR/$name.part" "$DOWNLOAD_DIR/$name"
  fi
done
if ! python3 -I "$RECIPE_DIR/scripts/discover.py" --check "$DOWNLOAD_DIR/measures.json" "$DOWNLOAD_DIR/stations.json" "$DISCOVERY"; then
  echo "listing validation failed (licence meta block or structure); removing listings"
  rm -f "$DOWNLOAD_DIR/measures.json" "$DOWNLOAD_DIR/stations.json"
  exit 1
fi

# --- Readings, one measure at a time (JOBS) ---------------------------------
echo "measures pinned=$(python3 -I "$EA" names "$MEASURES" | wc -l)"
set +e
python3 -I "$EA" names "$MEASURES" \
  | xargs -P "$JOBS" -n 1 bash "$RECIPE_DIR/scripts/fetch_one.sh" "$DOWNLOAD_DIR/readings"
xrc=$?
set -e
echo "fetch workers exit=$xrc"
if [[ -e "$STOP_FLAG" ]]; then
  echo "[$(date -Is)] the API answered HTTP 403/429 (throttling): run stopped early; $(cat "$STOP_FLAG")"
fi

if ! python3 -I "$EA" inventory "$MEASURES" "$DOWNLOAD_DIR/readings"; then
  du -sb "$DOWNLOAD_DIR"
  echo "[$(date -Is)] download INCOMPLETE: some measures missing (failed or deferred by the run budget); re-run to resume"
  exit 1
fi
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
