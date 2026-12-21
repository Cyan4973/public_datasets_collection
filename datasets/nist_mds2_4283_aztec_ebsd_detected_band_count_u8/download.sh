#!/usr/bin/env bash
# Download the NIST mds2-4283 release files this recipe uses:
#   * README.md (10,254 bytes, sha256 pinned from the NIST RMM record)
#   * the 44 standard EBSD maps <specimen>/<map>.h5oina listed in maps.tsv
#     (755,005,722 bytes total, 9.7-27.9 MB each; size and sha256 pinned from
#     the RMM record's component checksums).  The 4 HREBSD duplicates
#     (12.9-35.4 GB, with patterns) are NOT fetched.
# Each file is fetched resumably (curl -C -) into a .part file and accepted
# only if its size and sha256 equal the pinned values and it starts with the
# HDF5 signature; otherwise it is deleted and the script fails.
# NOTE: the per-file *.sha256 sidecars published next to the maps are stale for
# 37 of the 44 files; the RMM record checksum was confirmed against a full
# download of M789_T1_3563fps.h5oina, so only the RMM values are used.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_4283_aztec_ebsd_detected_band_count_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://data.nist.gov/od/ds/ark:/88434/mds2-4283"
README_SIZE=10254
README_SHA256="4da319b80c1a90866c56ea9d951b8162fef6b1b356e0c8f7c620de45f1279031"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

valid() {  # path size sha256 [require_hdf5]
  local f="$1" size="$2" sha="$3" hdf="${4:-}"
  [[ -f "$f" ]] || return 1
  [[ "$(stat -c %s "$f")" == "$size" ]] || return 1
  if [[ -n "$hdf" ]]; then
    [[ "$(head -c 8 "$f" | od -An -tx1 | tr -d ' \n')" == "894844460d0a1a0a" ]] || return 1
  fi
  echo "$sha  $f" | sha256sum -c --status -
}

fetch() {  # remote_rel local_path size sha256 [require_hdf5]
  local rel="$1" dest="$2" size="$3" sha="$4" hdf="${5:-}"
  if valid "$dest" "$size" "$sha" "$hdf"; then
    echo "present ok: $rel"
    return 0
  fi
  rm -f "$dest"
  mkdir -p "$(dirname "$dest")"
  local part="$dest.part"
  if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then
    echo "partial $part larger than pinned size; discarding" >&2
    rm -f "$part"
  fi
  local attempt
  for attempt in 1 2 3; do
    if [[ -f "$part" ]] && [[ "$(stat -c %s "$part")" == "$size" ]]; then
      break  # already complete; a resume request would only get HTTP 416
    fi
    if "${CURL[@]}" --continue-at - --output "$part" "$BASE/$rel"; then
      break
    fi
    echo "curl failed for $rel (attempt $attempt); retrying" >&2
    sleep 10
  done
  local got
  got="$(stat -c %s "$part" 2>/dev/null || echo 0)"
  if [[ "$got" != "$size" ]]; then
    echo "FATAL: $rel: got $got bytes, pinned $size" >&2
    (( got > size )) && rm -f "$part"
    exit 1
  fi
  if ! valid "$part" "$size" "$sha" "$hdf"; then
    echo "FATAL: $rel: sha256/signature mismatch (got $(sha256sum "$part" | cut -c1-64)); deleted" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$dest"
  echo "downloaded ok: $rel ($size bytes)"
}

# One-byte liveness probe.
"${CURL[@]}" --range 0-0 --output /dev/null "$BASE/README.md"

fetch "README.md" "$DOWNLOAD_DIR/README.md" "$README_SIZE" "$README_SHA256"
for dims in "IN718: 1000nm step size , 983x676 pixels" "M789: 250nm step size , 983x676 pixels" \
            "Ti64: 168nm step size , 976x671 pixels" "SS304: 330nm step size , 967x665 pixels" \
            "Software Version: AZtec 6.2.9274.7"; do
  grep -qF "$dims" "$DOWNLOAD_DIR/README.md" || { echo "FATAL: README lacks '$dims'" >&2; exit 1; }
done

n=0
total=0
while IFS=$'\t' read -r specimen trial map_id remote_path size_bytes sha256 fps xc yc; do
  [[ "$specimen" == "specimen" ]] && continue
  fetch "$remote_path" "$DOWNLOAD_DIR/$remote_path" "$size_bytes" "$sha256" hdf5
  n=$((n + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/maps.tsv"

if [[ "$n" != 44 || "$total" != 755005722 ]]; then
  echo "FATAL: fetched $n maps / $total bytes, expected 44 / 755005722" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID maps=$n bytes=$total"
