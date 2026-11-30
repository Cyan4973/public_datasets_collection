#!/usr/bin/env bash
# Fetch, for each of 40 pinned IRRMC/CSGID project tarballs (APS 19-ID, ADSC
# Quantum 315r SN 914), only a bounded byte-range prefix of the .tar.bz2 that
# covers the first .img frame member (about 6-10 MB of a 0.5-5 GB archive),
# plus the IRRMC home page (CC0 licence sentence) and each project page.
#
# The prefix grows from 6 MiB in 1 MiB steps (cap 24 MiB) until the decoded tar
# member is complete, so its final length is a deterministic function of the
# archive bytes. Every chunk must be an exact 206 Content-Range against the
# pinned archive size; partial chunks are kept and resumed. Transfers are
# stall-bounded (--speed-limit/--speed-time), never --max-time bounded.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="irrmc_aps19id_adsc_q315_diffraction_frames_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/irrmc_smv.py"
UA="openzl-public-datasets-acquisition/1.0"
HOME_URL="https://proteindiffraction.org/"
PROJECT_URL="https://proteindiffraction.org/project"
MIB=1048576
START=$((6 * MIB))
STEP=$MIB
CAP=$((24 * MIB))

mkdir -p "$DOWNLOAD_DIR/pages" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

fetch_small() {
  local url="$1" target="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
    --output "$target.part" "$url"
  mv "$target.part" "$target"
}

# grow_to URL PART TARGET_LEN TOTAL: extend PART with exact 206 ranges until it
# holds TARGET_LEN bytes (truncating if an earlier run went further).
grow_to() {
  local url="$1" part="$2" want="$3" total="$4"
  local chunk="$part.chunk" hdr="$part.hdr" attempt have rc got
  for attempt in $(seq 1 12); do
    have="$(file_size "$part")"
    if (( have > want )); then
      truncate -s "$want" "$part"
      have="$want"
    fi
    (( have == want )) && return 0
    rm -f "$chunk" "$hdr"
    rc=0
    curl --fail --silent --show-error --location --retry 3 --retry-delay 5 \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --max-filesize $((want - have + 65536)) --user-agent "$UA" \
      --range "$have-$((want - 1))" --dump-header "$hdr" --output "$chunk" "$url" || rc=$?
    got="$(file_size "$chunk")"
    if (( got > 0 )); then
      if python3 "$PY" check-range-headers "$hdr" "$have" "$((want - 1))" "$total" && (( got <= want - have )); then
        cat "$chunk" >> "$part"
      else
        echo "discarding chunk without the exact 206 Content-Range ($got bytes)"
      fi
    fi
    rm -f "$chunk" "$hdr"
    if (( rc != 0 )); then
      echo "curl exited $rc at $(file_size "$part")/$want bytes; pausing before resume"
      sleep $((attempt * 10))
    fi
  done
  echo "ERROR: could not grow $(basename "$part") to $want bytes" >&2
  return 1
}

# 1. Licence evidence.
fetch_small "$HOME_URL" "$DOWNLOAD_DIR/irrmc_home.html"
python3 "$PY" check-license "$DOWNLOAD_DIR/irrmc_home.html"

# 2. Project pages (DOI, 19-ID at APS, download link).
pins="$(python3 "$PY" pins)"
n_pins="$(printf '%s\n' "$pins" | wc -l)"
if (( n_pins != 40 )); then
  echo "ERROR: pin table yielded $n_pins projects, expected 40" >&2
  exit 1
fi
while IFS=$'\t' read -r project url total pinned; do
  page="$DOWNLOAD_DIR/pages/$project.html"
  if [[ ! -s "$page" ]] || ! python3 "$PY" check-page "$project" "$page" >/dev/null 2>&1; then
    fetch_small "$PROJECT_URL/$project/" "$page"
  fi
  python3 "$PY" check-page "$project" "$page"
done <<< "$pins"
echo "project pages ok ($n_pins)"

# 3. Bounded prefixes of the project tarballs.
count=0
total_prefix=0
while IFS=$'\t' read -r project url total pinned; do
  count=$((count + 1))
  target="$DOWNLOAD_DIR/$project.tar.bz2.prefix"
  part="$target.part"
  if [[ -f "$target" ]]; then
    if python3 "$PY" prefix-status "$project" "$target" >/dev/null 2>&1; then
      echo "cache_hit $project ($count/$n_pins) $(file_size "$target") bytes"
      total_prefix=$((total_prefix + $(file_size "$target")))
      continue
    fi
    echo "discarding invalid local prefix of $project"
    rm -f "$target"
  fi
  if [[ "$pinned" != "-" ]]; then
    targets=("$pinned")
  else
    targets=()
    for ((len = START; len <= CAP; len += STEP)); do targets+=("$len"); done
  fi
  done_flag=0
  for len in "${targets[@]}"; do
    grow_to "$url" "$part" "$len" "$total"
    rc=0
    python3 "$PY" prefix-status "$project" "$part" || rc=$?
    if (( rc == 0 )); then
      mv "$part" "$target"
      done_flag=1
      break
    elif (( rc != 10 )); then
      echo "ERROR: $project prefix failed bz2/tar/SMV validation; partial removed" >&2
      rm -f "$part"
      exit 1
    fi
  done
  if (( done_flag != 1 )); then
    echo "ERROR: $project frame member not complete within ${targets[-1]} bytes (truncated member)" >&2
    exit 1
  fi
  total_prefix=$((total_prefix + $(file_size "$target")))
  echo "ok $project ($count/$n_pins) prefix=$(file_size "$target") bytes"
done <<< "$pins"

echo "prefix bytes total: $total_prefix"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
