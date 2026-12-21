#!/usr/bin/env bash
# Fetch PhysioNet LTMM 1.0.0: the release SHA256SUMS.txt, all 71 top-level
# WFDB headers (cheap; used to re-derive the gain-group selection), the 11
# format-16 signal files whose v-acceleration channel has gain
# 5463.8346(16)/g, and the project landing page as license evidence.
# Every file is pinned by size and by the SHA-256 listed in the release
# SHA256SUMS.txt (scripts/ltmm_pins.py) and promoted from .part only on an
# exact match. LabWalks/, the clinical spreadsheets and the other 60 .dat
# files are not fetched.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="physionet_ltmm_dynaport_lower_back_v_accel_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
HEADER_DIR="$DOWNLOAD_DIR/headers"
LICENSE_DIR="$DOWNLOAD_DIR/license"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://physionet.org/files/ltmm/1.0.0"
LANDING_URL="https://physionet.org/content/ltmm/1.0.0/"

mkdir -p "$DOWNLOAD_DIR" "$HEADER_DIR" "$LICENSE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

file_size() { wc -c <"$1" | tr -d '[:space:]'; }
file_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

# fetch_pinned <url-name> <target-path> <size> <sha256>
# Resumable (curl -C - into .part), stall-bounded (no --max-time), promoted
# only on exact size + SHA-256. A completed target is re-hashed and skipped.
fetch_pinned() {
  local name="$1" target="$2" size="$3" sha="$4"
  local part="$target.part" attempt
  if [[ -f "$target" && "$(file_size "$target")" == "$size" && "$(file_sha256 "$target")" == "$sha" ]]; then
    echo "ok (cached) $name"
    return 0
  fi
  rm -f "$target"
  for attempt in 1 2 3 4 5 6; do
    if [[ -f "$part" ]] && (( $(file_size "$part") > size )); then rm -f "$part"; fi
    if [[ -f "$part" && "$(file_size "$part")" == "$size" ]] || \
       curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
         --speed-limit 1024 --speed-time 120 --max-filesize 400000000 \
         -sS -o "$part" "$BASE_URL/$name"; then
      if [[ "$(file_size "$part")" == "$size" && "$(file_sha256 "$part")" == "$sha" ]]; then
        mv "$part" "$target"
        echo "ok $name ($size bytes)"
        return 0
      fi
      echo "size/SHA-256 mismatch for $name (attempt $attempt, have $(file_size "$part") of $size); refetching"
      rm -f "$part"
    else
      echo "curl failed for $name (attempt $attempt, have $( [[ -f "$part" ]] && file_size "$part" || echo 0) of $size); will resume"
      sleep 10
    fi
  done
  echo "failed to fetch $name" >&2
  exit 1
}

PINS_TSV="$(python3 - "$RECIPE_DIR/scripts" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import ltmm_pins as p
print(f"SHA256SUMS.txt\tSHA256SUMS.txt\t{p.SHA256SUMS_BYTES}\t{p.SHA256SUMS_SHA256}")
for rec, size, sha in p.HEADERS:
    print(f"{rec}.hea\theaders/{rec}.hea\t{size}\t{sha}")
for r in p.keep_rows():
    print(f"{r['record']}.dat\t{r['record']}.dat\t{r['dat_bytes']}\t{r['dat_sha256']}")
PY
)"

n_files="$(grep -c . <<<"$PINS_TSV")"
echo "pinned files: $n_files"
count=0
while IFS=$'\t' read -r -u 3 name rel size sha; do
  [[ "$name" =~ ^(SHA256SUMS\.txt|(CO|FL)[0-9]{3}\.(hea|dat))$ ]] || { echo "unsafe pinned name: $name" >&2; exit 1; }
  [[ "$rel" =~ ^(headers/)?(SHA256SUMS\.txt|(CO|FL)[0-9]{3}\.(hea|dat))$ ]] || { echo "unsafe pinned path: $rel" >&2; exit 1; }
  [[ "$size" =~ ^[0-9]+$ && "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "bad pin for $name" >&2; exit 1; }
  fetch_pinned "$name" "$DOWNLOAD_DIR/$rel" "$size" "$sha"
  count=$((count + 1))
done 3<<<"$PINS_TSV"
echo "fetched/validated $count pinned files"

# License evidence: site-rendered landing page (not hash-pinned) must carry the
# access policy, the ODC-By 1.0 license name, the DOI and the lower-back 3D
# accelerometer description.
LANDING="$LICENSE_DIR/ltmm_1.0.0_landing.html"
curl -fsSL --retry 10 --retry-delay 5 --connect-timeout 30 --max-time 300 \
  --max-filesize 5000000 -o "$LANDING.part" "$LANDING_URL"
for needle in \
  "Anyone can access the files, as long as they conform to the terms of the specified license." \
  "Open Data Commons Attribution License v1.0" \
  "10.13026/C2S59C" \
  "3D accelerometer on their lower back for 3 consecutive days"; do
  grep -qF "$needle" "$LANDING.part" || { echo "landing page lacks: $needle" >&2; rm -f "$LANDING.part"; exit 1; }
done
mv "$LANDING.part" "$LANDING"

python3 "$RECIPE_DIR/scripts/ltmm_download_check.py" --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
