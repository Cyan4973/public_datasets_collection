#!/usr/bin/env bash
# Fetch the PhenoCam fair-use (license) page, the roilists API page, and the
# 131 pinned deciduous-broadleaf ROI colour-statistics files
# (<site>_DB_<seq>_roistats.csv, one per camera site) listed in selection.tsv.
# The roistats files are live (appended daily), so they are validated
# semantically (banner, site / Veg Type / ROI number / Version header, column
# header, trailing newline, per-row field counts) instead of being sha-pinned;
# build.sh applies a fixed date cutoff and verify.sh compares against
# pinned_output.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="phenocam_db_roistats_per_image_gcc_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$RECIPE_DIR/scripts/phenocam_gcc.py"
SELECTION="$RECIPE_DIR/selection.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0"
mkdir -p "$DOWNLOAD_DIR/roistats" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

# Small evidence files: bounded single requests.
fetch_small() {
  local target="$1" url="$2" part="$1.part"
  rm -f "$part"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 \
    --max-time 600 --max-filesize 50000000 --user-agent "$UA" --output "$part" "$url"
  [[ -s "$part" ]] || { echo "empty response for $url" >&2; exit 1; }
  mv "$part" "$target"
}

fetch_small "$DOWNLOAD_DIR/fairuse_statement.html" "https://phenocam.nau.edu/webcam/fairuse_statement/"
python3 -I "$TOOL" check-license --page "$DOWNLOAD_DIR/fairuse_statement.html"

fetch_small "$DOWNLOAD_DIR/roilists.json" "https://phenocam.nau.edu/api/roilists/?format=json&limit=2000"
python3 -I "$TOOL" check-api --api "$DOWNLOAD_DIR/roilists.json" --selection "$SELECTION"

# Resumable fetch of one roistats.csv into a .part file (stall-bounded, no
# --max-time). Returns non-zero on transport failure.
fetch_big() {
  local part="$1" url="$2"
  curl --globoff --fail --silent --show-error --location -C - \
    --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$part" "$url" </dev/null
}

remote_size() {
  curl --globoff --fail --silent --show-error --location --head \
    --retry 3 --retry-delay 5 --connect-timeout 30 --max-time 120 \
    --user-agent "$UA" "$1" </dev/null \
    | tr -d '\r' | awk 'tolower($1) == "content-length:" { n = $2 } END { if (n != "") print n }'
}

count=0
total=0
while IFS=$'\t' read -r roi site seq _sy _fd _ld _act _size url; do
  target="$DOWNLOAD_DIR/roistats/${roi}_roistats.csv"
  part="$target.part"
  if [[ -f "$target" ]] && python3 -I "$TOOL" check-csv --path "$target" --roi "$roi" --site "$site" --seq "$seq" </dev/null; then
    echo "reuse $(basename "$target")"
  else
    rm -f "$target"
    ok=0
    # A complete .part left by an interrupted run (killed after transfer,
    # before rename) would get HTTP 416 on resume: accept it only if its size
    # equals the current remote Content-Length and it validates.
    if [[ -s "$part" ]]; then
      remote="$(remote_size "$url" || true)"
      if [[ -n "$remote" && "$remote" == "$(stat -c %s "$part")" ]] \
        && python3 -I "$TOOL" check-csv --path "$part" --roi "$roi" --site "$site" --seq "$seq" </dev/null; then
        ok=1
      fi
    fi
    for attempt in 1 2 3 4 5; do
      [[ "$ok" == 1 ]] && break
      if fetch_big "$part" "$url" \
        && python3 -I "$TOOL" check-csv --path "$part" --roi "$roi" --site "$site" --seq "$seq" </dev/null; then
        ok=1; break
      fi
      # A failed check on a resumed live file may mean the upstream file was
      # rewritten between attempts: restart that file from byte 0.
      echo "attempt $attempt failed for $roi; restarting this file from scratch"
      rm -f "$part"
      sleep $((attempt * 10))
    done
    [[ "$ok" == 1 ]] || { echo "could not fetch a valid copy of $url" >&2; exit 1; }
    mv "$part" "$target"
    echo "fetched $(basename "$target") bytes=$(stat -c %s "$target")"
  fi
  total=$((total + $(stat -c %s "$target")))
  count=$((count + 1))
done < <(tail -n +2 "$SELECTION")
[[ "$count" == "131" ]] || { echo "selection row count changed: $count" >&2; exit 1; }

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count roistats_bytes=$total"
