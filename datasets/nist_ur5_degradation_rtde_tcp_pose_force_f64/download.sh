#!/usr/bin/env bash
# Download the NIST "Degradation Measurement of Robot Arm Position Accuracy"
# (ark:/88434/mds11fxs51, doi:10.18434/M31962) UR5 controller logs:
#   * the data.nist.gov RMM record JSON (license / accessLevel check)
#   * ur5testresult_header.xlsx (column naming; size + sha256 pinned)
#   * the 18 ur5testresult_*.csv run files listed in sources.tsv, fetched
#     through their https://www.nist.gov/document/<slug> links (302 to
#     /system/files/documents/2017/11/09/<file>), resumable, size-pinned and
#     sha256-pinned when sources.tsv carries a hash instead of 'unpinned'
#     (NIST publishes none; hashes are recorded from the first download into
#     sha256sums.txt and then copied into sources.tsv).
# Each run file is parsed strictly (13 groups shaped [1, 6 x 12] per line,
# increasing ROBOT_TIME, >= 5,000 rows) before it is accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_ur5_degradation_rtde_tcp_pose_force_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RUNS_DIR="$DOWNLOAD_DIR/runs"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
RMM_URL="https://data.nist.gov/rmm/records?ediid=754A77D9DA1E771AE0532457068179851962"
DOC_BASE="https://www.nist.gov/document"
HEADER_URL="$DOC_BASE/ur5testresultheaderxlsx"
HEADER_SIZE=14915
HEADER_SHA256="5e2ccc1ccf58bb91469b9260dafaddef05257a5f2c24dcc511e88a3d72721e52"
EXPECTED_RUNS=18
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$RUNS_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# ------------------------------------------------------------------ record
"${CURL[@]}" --max-time 300 --max-filesize 5000000 --output "$DOWNLOAD_DIR/rmm_record.json.part" "$RMM_URL"
python3 -I "$RECIPE_DIR/scripts/check_record.py" "$DOWNLOAD_DIR/rmm_record.json.part"
mv "$DOWNLOAD_DIR/rmm_record.json.part" "$DOWNLOAD_DIR/rmm_record.json"

# ------------------------------------------------------------------ header
HEADER="$DOWNLOAD_DIR/ur5testresult_header.xlsx"
if ! { [[ -f "$HEADER" ]] && echo "$HEADER_SHA256  $HEADER" | sha256sum -c --status -; }; then
  "${CURL[@]}" --max-time 300 --max-filesize 1000000 --output "$HEADER.part" "$HEADER_URL"
  [[ "$(stat -c %s "$HEADER.part")" == "$HEADER_SIZE" ]] || { echo "FATAL: header size $(stat -c %s "$HEADER.part") != $HEADER_SIZE" >&2; exit 1; }
  echo "$HEADER_SHA256  $HEADER.part" | sha256sum -c --status - || { echo "FATAL: header sha256 mismatch" >&2; exit 1; }
  mv "$HEADER.part" "$HEADER"
fi
python3 -I -c "import sys; sys.path.insert(0, sys.argv[1]); import rtde_rows; rtde_rows.check_header(sys.argv[2]); print('header ok: group 10 = ROBOT_CARTESIAN_COORD_TOOL (BD-BI), group 11 = ROBOT_TCP_FORCE (BJ-BO)')" \
  "$RECIPE_DIR/scripts" "$HEADER"

# -------------------------------------------------------------------- runs
[[ "$(head -n 1 "$SOURCES")" == $'run_id\tstart\tspeed\tpayload_lb\treplicate\tdocument_slug\tfile_name\tsize_bytes\tsha256' ]] \
  || { echo "FATAL: sources.tsv header changed" >&2; exit 1; }
SUMS="$DOWNLOAD_DIR/sha256sums.txt.part"
: > "$SUMS"
count=0; total=0
while IFS=$'\t' read -r -u 3 run_id _start _speed _payload _rep slug fname size sha; do
  [[ "$run_id" == "run_id" ]] && continue
  [[ "$sha" == "unpinned" ]] && sha=""
  [[ -z "$sha" || "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "FATAL: malformed sha256 for $run_id" >&2; exit 1; }
  [[ "$fname" =~ ^ur5testresult_[A-Za-z0-9._]+\.csv$ && "$size" =~ ^[0-9]+$ ]] \
    || { echo "FATAL: malformed sources.tsv row $run_id" >&2; exit 1; }
  count=$((count + 1))
  out="$RUNS_DIR/$fname"
  ok="$out.validated"
  if [[ -f "$out" && -f "$ok" && "$(stat -c %s "$out")" == "$size" ]] \
     && { [[ -z "$sha" ]] || echo "$sha  $out" | sha256sum -c --status -; }; then
    echo "reuse $fname"
  else
    rm -f "$out" "$ok"
    part="$out.part"
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
    for attempt in 1 2 3; do
      if [[ -f "$part" ]] && (( $(stat -c %s "$part") == size )); then break; fi
      "${CURL[@]}" --continue-at - --max-filesize $((size + 1048576)) --output "$part" "$DOC_BASE/$slug" \
        || echo "curl failed attempt=$attempt $fname" >&2
    done
    got=$(stat -c %s "$part" 2>/dev/null || echo 0)
    [[ "$got" == "$size" ]] || { echo "FATAL: $fname size $got != pinned $size" >&2; exit 1; }
    if [[ -n "$sha" ]]; then
      echo "$sha  $part" | sha256sum -c --status - || { echo "FATAL: $fname sha256 mismatch (pinned $sha)" >&2; exit 1; }
    fi
    python3 -I "$RECIPE_DIR/scripts/validate_run.py" "$part" > "$part.summary"
    mv "$part" "$out"
    mv "$part.summary" "$ok"
  fi
  cat "$ok"
  actual=$(sha256sum "$out" | cut -d' ' -f1)
  if [[ -z "$sha" ]]; then
    echo "UNPINNED sha256 $fname $actual (record into sources.tsv)"
  fi
  printf '%s  %s\n' "$actual" "$fname" >> "$SUMS"
  total=$((total + size))
  echo "[$(date -Is)] $count/$EXPECTED_RUNS run=$run_id file=$fname bytes=$size"
done 3< "$SOURCES"

[[ "$count" == "$EXPECTED_RUNS" ]] || { echo "FATAL: run count $count != $EXPECTED_RUNS" >&2; exit 1; }
mv "$SUMS" "$DOWNLOAD_DIR/sha256sums.txt"
echo "[$(date -Is)] download done runs=$count run_bytes=$total"
