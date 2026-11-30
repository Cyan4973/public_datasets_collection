#!/usr/bin/env bash
# Download the two pinned Neubrex RFS-DSS "strain change - smf 2 - evo 4"
# HDF5 files of GDR submission 1721 (Utah FORGE well 16B(78)-32, August 2024
# circulation test), plus the submission page as license evidence.
#
# Resources (anonymous HTTPS, no API keys):
#   * part 1: 233,501,617 bytes, Last-Modified 2025-03-06 20:32:20 GMT
#   * part 2: 288,035,762 bytes, Last-Modified 2025-03-06 20:32:25 GMT
#   * https://gdr.openei.org/submissions/1721 (HTML, ~117 KB): must carry the
#     CC BY 4.0 license link in its schema.org JSON-LD block.
# Big files are fetched resumably (curl -C -) into .part files with
# stall-based abort (--speed-limit/--speed-time, no --max-time), checked for
# their exact byte size, renamed, and then semantically validated (HDF5
# structure, dtype, chunk grid, attributes, time-stamp pins, all-zero
# reference row) by scripts/validate_download.py.  SHA-256 digests are
# recorded in checksums.sha256 and compared against the pins below when set.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdr_forge_16b_neubrex_rfs_dss_strain_change_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
BASE="https://gdr.openei.org/files/1721"
PAGE_URL="https://gdr.openei.org/submissions/1721"

# local name | URL-encoded remote name | size | sha256 (pinned after the first download, 2026-11-30)
FILES=(
  "Utah Forge 16B(78)-32 - strain change - smf 2 - evo 4 - part 1.h5|Utah%20Forge%2016B%2878%29-32%20-%20strain%20change%20-%20smf%202%20-%20evo%204%20-%20part%201.h5|233501617|a5be6ff4769acfd8e7563bd1f9cbeef2cdd72cf3d9f73183f6b3f63421e13adc"
  "Utah Forge 16B(78)-32 - strain change - smf 2 - evo 4 - part 2.h5|Utah%20Forge%2016B%2878%29-32%20-%20strain%20change%20-%20smf%202%20-%20evo%204%20-%20part%202.h5|288035762|cbc1e6f5cdfbf975a70d8291d1cf07704b2af39af8a66d1510661afa4d161808"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# ---------------------------------------------------------------- license evidence
page="$DOWNLOAD_DIR/gdr_submission_1721.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --connect-timeout 30 \
  --max-time 300 --user-agent "$UA" --output "$page.part" "$PAGE_URL"
grep -qF '"license": "https://creativecommons.org/licenses/by/4.0/"' "$page.part" || {
  echo "FATAL: submission page lacks the CC BY 4.0 JSON-LD license" >&2; exit 1; }
grep -qF '"identifier": "https://doi.org/10.15121/2531108"' "$page.part" || {
  echo "FATAL: submission page lacks DOI 10.15121/2531108" >&2; exit 1; }
grep -qF 'strain change - smf 2 - evo 4 - part 2.h5' "$page.part" || {
  echo "FATAL: submission page no longer lists the strain-change files" >&2; exit 1; }
mv "$page.part" "$page"
echo "license evidence ok: $PAGE_URL JSON-LD license = CC BY 4.0, DOI 10.15121/2531108"

# ------------------------------------------------------------------- HDF5 files
: > "$DOWNLOAD_DIR/checksums.sha256.part"
for entry in "${FILES[@]}"; do
  IFS='|' read -r name remote size sha <<< "$entry"
  target="$DOWNLOAD_DIR/$name"
  url="$BASE/$remote"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "reuse $name ($size bytes)"
  else
    rm -f "$target"
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    ok=0
    for attempt in 1 2 3 4 5; do
      echo "[$(date -Is)] fetch attempt=$attempt $url (have $(stat -c %s "$target.part" 2>/dev/null || echo 0) of $size)"
      if curl --fail --location --silent --show-error -C - \
           --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
           --speed-limit 1024 --speed-time 120 --max-filesize 400000000 \
           --user-agent "$UA" --output "$target.part" "$url"; then
        if [[ "$(stat -c %s "$target.part")" == "$size" ]]; then
          ok=1
          break
        fi
        echo "size mismatch: got $(stat -c %s "$target.part"), expected $size" >&2
        if [[ "$(stat -c %s "$target.part")" -gt "$size" ]]; then rm -f "$target.part"; fi
      else
        echo "curl failed attempt=$attempt (partial file kept for resume)" >&2
      fi
      sleep $((attempt * 10))
    done
    [[ "$ok" == 1 ]] || { echo "FATAL: could not fetch $url" >&2; exit 1; }
    head -c 8 "$target.part" | cmp -s - <(printf '\x89HDF\r\n\032\n') || {
      echo "FATAL: $name does not start with the HDF5 signature" >&2; rm -f "$target.part"; exit 1; }
    mv "$target.part" "$target"
  fi
  got_sha="$(sha256sum "$target" | awk '{print $1}')"
  if [[ -n "$sha" && "$got_sha" != "$sha" ]]; then
    echo "FATAL: sha256 mismatch for $name: $got_sha != $sha" >&2
    exit 1
  fi
  printf '%s  %s\n' "$got_sha" "$name" >> "$DOWNLOAD_DIR/checksums.sha256.part"
  echo "ok $name size=$size sha256=$got_sha"
done
mv "$DOWNLOAD_DIR/checksums.sha256.part" "$DOWNLOAD_DIR/checksums.sha256"

# ------------------------------------------------------- semantic HDF5 validation
PYTHONDONTWRITEBYTECODE=1 python3 "$RECIPE_DIR/scripts/validate_download.py" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
