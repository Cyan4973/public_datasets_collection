#!/usr/bin/env bash
# Fetch the PhysioNet MICRO standstill releases music-motion-2012 1.0 and
# music-motion-2015 1.0: each release's SHA256SUMS.txt and LICENSE.txt, the 20
# Qualisys TSV exports (2012 mocap_data/nmA..nmH.tsv, 2015
# movement_data/NM0001..NM0012.tsv, 222,324,738 bytes) and the two project
# landing pages as license evidence. Every file except the landing pages is
# pinned by size and SHA-256 (scripts/micro_pins.py) and promoted from .part
# only on an exact match. Demographics, questionnaires, audio and code are
# never fetched.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="physionet_micro_standstill_qualisys_head_marker_z_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LICENSE_DIR="$DOWNLOAD_DIR/license"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$DOWNLOAD_DIR/2012" "$DOWNLOAD_DIR/2015" "$LICENSE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

file_size() { wc -c <"$1" | tr -d '[:space:]'; }
file_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

# Files are at most 16 MB: resumable fetch into .part (stall-bounded, never a
# hard --max-time), check size and SHA-256, then promote.
fetch_pinned() {
  local rel="$1" url="$2" size="$3" sha="$4"
  local target="$DOWNLOAD_DIR/$rel" part="$DOWNLOAD_DIR/$rel.part" attempt
  if [[ -f "$target" && "$(file_size "$target")" == "$size" && "$(file_sha256 "$target")" == "$sha" ]]; then
    echo "have $rel"
    return 0
  fi
  rm -f "$target"
  for attempt in 1 2 3 4 5; do
    if [[ -f "$part" ]] && (( $(file_size "$part") > size )); then rm -f "$part"; fi
    if curl -fL -sS -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 -o "$part" "$url"; then
      if [[ "$(file_size "$part")" == "$size" && "$(file_sha256 "$part")" == "$sha" ]]; then
        mv "$part" "$target"
        echo "fetched $rel ($size bytes)"
        return 0
      fi
      echo "size/SHA-256 mismatch for $rel (attempt $attempt); refetching" >&2
      rm -f "$part"
    else
      echo "curl failed for $rel (attempt $attempt); will resume" >&2
      sleep 5
    fi
  done
  echo "failed to fetch $rel" >&2
  exit 1
}

PINS_TSV="$(python3 -I - "$RECIPE_DIR/scripts" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import micro_pins as p
for year, rel in p.RELEASES.items():
    print(f"{year}/SHA256SUMS.txt\t{rel['base_url']}/SHA256SUMS.txt\t{rel['sums_bytes']}\t{rel['sums_sha256']}")
    print(f"{year}/LICENSE.txt\t{rel['base_url']}/LICENSE.txt\t{p.LICENSE_BYTES}\t{p.LICENSE_SHA256}")
for r in p.tsv_rows():
    print(f"{r['file']}\t{r['url']}\t{r['size']}\t{r['sha256']}")
PY
)"

n_files="$(grep -c . <<<"$PINS_TSV")"
echo "pinned files: $n_files"
count=0
while IFS=$'\t' read -r -u 3 rel url size sha; do
  [[ "$rel" =~ ^(2012|2015)/(SHA256SUMS\.txt|LICENSE\.txt|nm[A-H]\.tsv|NM00(0[1-9]|1[0-2])\.tsv)$ ]] || { echo "unsafe pinned name: $rel" >&2; exit 1; }
  [[ "$url" =~ ^https://physionet\.org/files/music-motion-(2012|2015)/1\.0/ ]] || { echo "unexpected url: $url" >&2; exit 1; }
  [[ "$size" =~ ^[0-9]+$ && "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "bad pin for $rel" >&2; exit 1; }
  fetch_pinned "$rel" "$url" "$size" "$sha"
  count=$((count + 1))
done 3<<<"$PINS_TSV"
echo "fetched/validated $count pinned files"

# License evidence: site-rendered landing pages (not hash-pinned) must carry the
# access policy, the CC BY 4.0 license name, the head-marker statement and the
# Qualisys instrument.
for year in 2012 2015; do
  landing="$LICENSE_DIR/music-motion-${year}_1.0_landing.html"
  curl -fsSL --retry 10 --retry-delay 5 --connect-timeout 30 --max-time 300 \
    --max-filesize 5000000 -o "$landing.part" "https://physionet.org/content/music-motion-${year}/1.0/"
  for needle in \
    "Anyone can access the files, as long as they conform to the terms of the specified license." \
    "Creative Commons Attribution 4.0 International Public License" \
    "reflective marker placed on the head of each participant" \
    "Qualisys"; do
    grep -qF "$needle" "$landing.part" || { echo "$year landing page lacks: $needle" >&2; rm -f "$landing.part"; exit 1; }
  done
  mv "$landing.part" "$landing"
done

python3 -I "$RECIPE_DIR/scripts/micro_download_check.py" --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
