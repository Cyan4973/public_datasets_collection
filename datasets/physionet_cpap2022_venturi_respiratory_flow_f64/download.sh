#!/usr/bin/env bash
# Fetch PhysioNet pressure-flow-circum-cpap 1.0.0 (University of Canterbury
# CPAP2022 trial): the release SHA256SUMS.txt, README.txt and LICENSE.txt, the
# 269 processed trial CSVs processed-data/<PEEP>cmH2O_<type>/Subject_<n>_<PEEP>cmH20_<type>_breaths.csv
# (about 123.2 MB; raw-data/ is NOT fetched) and the project landing page as
# license evidence. Every file is pinned by exact size and SHA-256
# (scripts/cpap_pins.py, list taken from SHA256SUMS.txt) and promoted from
# .part only on an exact match.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="physionet_cpap2022_venturi_respiratory_flow_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LICENSE_DIR="$DOWNLOAD_DIR/license"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://physionet.org/files/pressure-flow-circum-cpap/1.0.0"
LANDING_URL="https://physionet.org/content/pressure-flow-circum-cpap/1.0.0/"

mkdir -p "$DOWNLOAD_DIR" "$LICENSE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

file_size() { wc -c <"$1" | tr -d '[:space:]'; }
file_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

# Files are at most 1.2 MB: resumable fetch into .part (stall-bounded by
# --speed-limit/--speed-time, never a hard --max-time), check exact size and
# SHA-256, then promote. Re-runs skip files already validated.
fetch_pinned() {
  local name="$1" size="$2" sha="$3"
  local target="$DOWNLOAD_DIR/$name" part="$DOWNLOAD_DIR/$name.part" attempt
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" && "$(file_size "$target")" == "$size" && "$(file_sha256 "$target")" == "$sha" ]]; then
    return 0
  fi
  rm -f "$target"
  for attempt in 1 2 3 4 5; do
    if [[ -f "$part" ]] && (( $(file_size "$part") > size )); then rm -f "$part"; fi
    if [[ -f "$part" ]] && (( $(file_size "$part") == size )) && [[ "$(file_sha256 "$part")" == "$sha" ]]; then
      mv "$part" "$target"
      return 0
    fi
    if curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 --max-filesize 5000000 -sS -o "$part" "$BASE_URL/$name"; then
      if [[ "$(file_size "$part")" == "$size" && "$(file_sha256 "$part")" == "$sha" ]]; then
        mv "$part" "$target"
        return 0
      fi
      echo "size/SHA-256 mismatch for $name (attempt $attempt); refetching"
      rm -f "$part"
    else
      echo "curl failed for $name (attempt $attempt); will resume"
      sleep 5
    fi
  done
  echo "failed to fetch $name" >&2
  exit 1
}

PINS_TSV="$(python3 -I - "$RECIPE_DIR/scripts" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import cpap_pins as p
for name, size, sha in p.META_PINS:
    print(f"{name}\t{size}\t{sha}")
for rel, _subj, _peep, _btype, size, sha in p.TRIAL_PINS:
    print(f"{rel}\t{size}\t{sha}")
PY
)"

n_files="$(grep -c . <<<"$PINS_TSV")"
echo "pinned files: $n_files"
count=0
while IFS=$'\t' read -r -u 3 name size sha; do
  [[ "$name" =~ ^((SHA256SUMS|README|LICENSE)\.txt|processed-data/[048]cmH2O_(norm|pant|deep)/Subject_[0-9]{1,2}_[048]cmH20_(norm|pant|deep)_breaths\.csv)$ ]] \
    || { echo "unsafe pinned name: $name" >&2; exit 1; }
  [[ "$size" =~ ^[0-9]+$ && "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "bad pin for $name" >&2; exit 1; }
  fetch_pinned "$name" "$size" "$sha"
  count=$((count + 1))
  if (( count % 25 == 0 )); then echo "[$(date -Is)] progress $count/$n_files"; fi
done 3<<<"$PINS_TSV"
echo "fetched/validated $count pinned files"

# License evidence: site-rendered landing page (not hash-pinned) must carry the
# access policy, the CC BY 4.0 license name, the instrument, the rate and the DOI.
LANDING="$LICENSE_DIR/pressure-flow-circum-cpap_1.0.0_landing.html"
curl -fsSL --retry 10 --retry-delay 5 --connect-timeout 30 --max-time 300 \
  --max-filesize 5000000 -o "$LANDING.part" "$LANDING_URL"
for needle in \
  "Anyone can access the files, as long as they conform to the terms of the specified license." \
  "Creative Commons Attribution 4.0 International Public License" \
  "bi-directional Venturi" \
  "(at 100Hz)" \
  "10.13026/25q9-y416"; do
  grep -qF "$needle" "$LANDING.part" || { echo "landing page lacks: $needle" >&2; rm -f "$LANDING.part"; exit 1; }
done
mv "$LANDING.part" "$LANDING"

python3 -I "$RECIPE_DIR/scripts/cpap_download_check.py" --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
