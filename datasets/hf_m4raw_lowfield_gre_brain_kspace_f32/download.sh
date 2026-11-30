#!/usr/bin/env bash
# Download the pinned M4Raw Brain v1.6 metadata and 24 GRE repetition-1 H5
# files (phase-corrected regime) from the Hugging Face dataset repository
# mylyu/M4Raw_brain at revision 46cb84455c0d6653b3b4afe27d56b10fbd4cd424.
#
#   * metadata/acquisitions.tsv, metadata/file_inventory.tsv, LICENSE,
#     README.md, H5_FORMAT.md (sha256-pinned below).  README must declare
#     `license: cc-by-4.0` and LICENSE must be the CC BY 4.0 legal code.
#   * the selection is re-derived from the two TSVs (scripts/selection.py) and
#     must equal the committed sources.tsv exactly.
#   * each H5 (13.0-14.1 MB, ~329.5 MB total) is fetched with resumable curl
#     into a .part file, then checked for exact size, the sha256 published in
#     file_inventory.tsv, the CRC-32 of the original Zenodo zip member, and a
#     full pure-stdlib HDF5 decode of `kspace` (scripts/validate_download.py)
#     before it is renamed into place.  Re-runs skip validated files and
#     resume partial ones.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_m4raw_lowfield_gre_brain_kspace_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
UPSTREAM="$DOWNLOAD_DIR/upstream"
H5_DIR="$DOWNLOAD_DIR/multicoil_gre"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REVISION="46cb84455c0d6653b3b4afe27d56b10fbd4cd424"
BASE="https://huggingface.co/datasets/mylyu/M4Raw_brain/resolve/$REVISION"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$UPSTREAM" "$H5_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# name|sha256|bytes  (relative to the repository root at $REVISION)
META=(
  "metadata/acquisitions.tsv|3859a406168023d610970d08f39ea70b9a44971ebc2b9ee38bed439864ca0c06|505426"
  "metadata/file_inventory.tsv|e72246ba3bd34761663038280127096732368b54d331439418d56d06a8f16c8b|248662"
  "LICENSE|f5b745ef98087f531e719ee8ca6a96809444573ecc7173c6fa68eaad39b3cc3f|18658"
  "README.md|f9ef4f8b79407ecbd02d13883e16194ebd71e5cb5455ad032d3b6fc0234f501a|11135"
  "H5_FORMAT.md|5500e3f469f8838add48b2d2b32e1481a433c99537a096b8b480dabaeb230502|4126"
)

for entry in "${META[@]}"; do
  IFS='|' read -r rel sha bytes <<<"$entry"
  target="$UPSTREAM/$(basename "$rel")"
  if [[ -f "$target" ]] && echo "$sha  $target" | sha256sum -c --status -; then
    echo "have $rel"
    continue
  fi
  rm -f "$target.part"
  "${CURL[@]}" --max-filesize 2000000 --output "$target.part" "$BASE/$rel"
  if [[ "$(stat -c %s "$target.part")" != "$bytes" ]] || ! echo "$sha  $target.part" | sha256sum -c --status -; then
    echo "FATAL: $rel does not match pinned size/sha256 (got $(stat -c %s "$target.part") bytes, $(sha256sum "$target.part" | cut -c1-64))" >&2
    exit 1
  fi
  mv "$target.part" "$target"
  echo "fetched $rel ($bytes bytes)"
done

grep -qx 'license: cc-by-4.0' "$UPSTREAM/README.md" || { echo "FATAL: README lacks 'license: cc-by-4.0'" >&2; exit 1; }
head -n 1 "$UPSTREAM/LICENSE" | grep -qx 'Attribution 4.0 International' || { echo "FATAL: LICENSE is not CC BY 4.0" >&2; exit 1; }
grep -q 'byte-identical' "$UPSTREAM/README.md" || { echo "FATAL: README lacks the Zenodo byte-identity statement" >&2; exit 1; }

python3 "$RECIPE_DIR/scripts/selection.py" "$UPSTREAM/acquisitions.tsv" "$UPSTREAM/file_inventory.tsv" > "$DOWNLOAD_DIR/sources.derived.tsv"
if ! cmp -s "$DOWNLOAD_DIR/sources.derived.tsv" "$RECIPE_DIR/sources.tsv"; then
  diff "$DOWNLOAD_DIR/sources.derived.tsv" "$RECIPE_DIR/sources.tsv" >&2 || true
  echo "FATAL: re-derived selection differs from committed sources.tsv" >&2
  exit 1
fi
echo "selection re-derived: $(($(wc -l <"$RECIPE_DIR/sources.tsv") - 1)) files"

total=0
while IFS=$'\t' read -r scan_id rel bytes sha crc; do
  [[ "$scan_id" == "scan_id" ]] && continue
  target="$H5_DIR/$(basename "$rel")"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$bytes" ]] && echo "$sha  $target" | sha256sum -c --status -; then
    echo "have $rel"
    total=$((total + bytes))
    continue
  fi
  rm -f "$target"
  part="$target.part"
  if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$bytes" ]]; then
    echo "discarding oversized partial $part"
    rm -f "$part"
  fi
  ok=0
  for attempt in 1 2 3 4 5; do
    if "${CURL[@]}" -C - --max-filesize 20000000 --output "$part" "$BASE/$rel"; then
      ok=1
      break
    fi
    echo "curl failed attempt=$attempt rel=$rel partial=$(stat -c %s "$part" 2>/dev/null || echo 0)" >&2
    if [[ -f "$part" && "$(stat -c %s "$part")" -ge "$bytes" ]]; then
      rm -f "$part"  # complete-but-failing partial: restart from scratch
    fi
    sleep 10
  done
  [[ "$ok" == 1 ]] || { echo "FATAL: could not download $rel" >&2; exit 1; }
  if ! report="$(python3 "$RECIPE_DIR/scripts/validate_download.py" "$part" "$bytes" "$sha" "$crc")"; then
    echo "FATAL: $rel failed validation; removing partial" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  total=$((total + bytes))
  echo "fetched $rel: $report"
done <"$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID h5_bytes=$total"
