#!/usr/bin/env bash
# Fetch the 25 pinned RELION particle STAR files (2,964,351,324 bytes) listed
# in scripts/star_files.tsv from the EMPIAR FTP/HTTPS mirror, plus the EMPIAR
# FAQ page carrying the CC0 statement.  Transfers resume from .part files and
# are stall-bounded (no hard time limit).  Each file must match its pinned
# size and first-64-KiB SHA-256, and must parse as one RELION particle loop
# with rot/tilt/psi that passes the float32 round-trip guard on tilt, before
# it is moved into place.  Whole-file SHA-256 values are pinned and enforced.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="empiar_relion_refine3d_particle_euler_angles_f64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/relion_star.py"
UA="openzl-public-datasets-acquisition/1.0"
FAQ_URL="https://www.ebi.ac.uk/empiar/faq"

mkdir -p "$DOWNLOAD_DIR/star" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

read -r COUNT TOTAL _QUICK < <(python3 "$PY" constants)
if [[ "$COUNT $TOTAL" != "25 2964351324" ]]; then
  echo "ERROR: unexpected pin table totals ($COUNT files, $TOTAL bytes)" >&2
  exit 1
fi

# Licence evidence: EMPIAR serves the CC0 sentence only to a non-default UA.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/empiar_faq.html.part" "$FAQ_URL"
mv "$DOWNLOAD_DIR/empiar_faq.html.part" "$DOWNLOAD_DIR/empiar_faq.html"
python3 "$PY" check-license "$DOWNLOAD_DIR/empiar_faq.html"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

# fetch_whole URL TARGET SIZE: resumable, stall-bounded download into TARGET.part.
fetch_whole() {
  local url="$1" target="$2" want="$3" part="$2.part" attempt rc have
  for attempt in 1 2 3 4 5 6 7 8; do
    have="$(file_size "$part")"
    if (( have > want )); then
      echo "oversized partial $(basename "$part") ($have > $want); restarting"
      rm -f "$part"
      have=0
    fi
    (( have == want )) && break
    echo "get $(basename "$target") attempt=$attempt resume_from=$have of $want"
    rc=0
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
      --max-filesize "$want" --user-agent "$UA" --output "$part" "$url" || rc=$?
    if (( rc != 0 )); then
      echo "curl exited $rc; pausing before retry"
      sleep $((attempt * 10))
    fi
  done
  if [[ "$(file_size "$part")" != "$want" ]]; then
    echo "ERROR: $(basename "$target") has $(file_size "$part") bytes, expected $want" >&2
    exit 1
  fi
}

# Drop stale payloads of keys that are no longer pinned (e.g. e10641, removed
# after its rot/tilt turned out to sit on a coarse HEALPix order-4 grid).
mapfile -t PIN_KEYS < <(python3 "$PY" pins | cut -f1)
shopt -s nullglob
for f in "$DOWNLOAD_DIR/star/"*; do
  b="$(basename "$f")"; k="${b%%.star*}"
  if [[ " ${PIN_KEYS[*]} " != *" $k "* ]]; then
    echo "removing unpinned payload $b"
    rm -f "$f"
  fi
done
shopt -u nullglob

n=0
FAILED=()
while IFS=$'\t' read -r key size url; do
  n=$((n + 1))
  target="$DOWNLOAD_DIR/star/$key.star"
  if [[ -f "$target" ]]; then
    if python3 "$PY" check-file "$target" "$key" --quick >/dev/null 2>&1; then
      echo "cache_hit $key ($n/$COUNT)"
      continue
    fi
    echo "discarding invalid local file $key.star"
    rm -f "$target"
  fi
  echo "fetch $key ($n/$COUNT) $url"
  fetch_whole "$url" "$target" "$size"
  if ! python3 "$PY" check-file "$target.part" "$key"; then
    # Keep going so one bad file does not force re-fetching the others; the
    # rejected payload is kept aside for inspection and the run fails below.
    echo "ERROR: $key failed semantic validation; kept as $key.star.rejected" >&2
    mv "$target.part" "$target.rejected"
    FAILED+=("$key")
    continue
  fi
  mv "$target.part" "$target"
done < <(python3 "$PY" pins)

if (( n != COUNT )); then
  echo "ERROR: pin table yielded $n files, expected $COUNT" >&2
  exit 1
fi
if (( ${#FAILED[@]} > 0 )); then
  echo "ERROR: ${#FAILED[@]} file(s) failed validation: ${FAILED[*]}" >&2
  exit 1
fi
echo "sha256 of downloaded files (for pinning):"
(cd "$DOWNLOAD_DIR/star" && sha256sum ./*.star)
echo "[$(date -Is)] download done dataset=$DATASET_ID"
