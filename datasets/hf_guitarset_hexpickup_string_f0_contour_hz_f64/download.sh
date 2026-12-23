#!/usr/bin/env bash
# Download only what is needed from the GuitarSet HF Parquet repack (jhartquist/guitarset,
# commit-pinned): the dataset card + LICENSE (license evidence), and byte ranges of the
# 18 parquet files listed in resources.tsv:
#   * the exact footer of each file (sha256-pinned)
#   * per row group (5 per file), the `track_id` column chunk and the
#     `f0_by_string.list.element.list.element.hz` column chunk
# The parquet files are 8.7 GB in total (mostly embedded WAV audio); the ranges are
# 14,120,268 bytes. Every range is size-checked, every footer is sha256-checked and
# re-parsed against the pinned ranges, and finally every row group is fully decoded
# (page headers, ZSTD, levels, 6 string lists per track, footer level histograms and
# min/max) before the download counts as complete.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_guitarset_hexpickup_string_f0_contour_hz_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="jhartquist/guitarset"
REV="4aca25487bef5cb0d2c4ec146218f9145402a776"
FILE_BASE="https://huggingface.co/datasets/$REPO/resolve/$REV"
RAW_BASE="https://huggingface.co/datasets/$REPO/raw/$REV"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
GSF0="$RECIPE_DIR/scripts/gsf0.py"
UA="openzl-public-datasets-guitarset/1.0"

mkdir -p "$DOWNLOAD_DIR/footers" "$DOWNLOAD_DIR/chunks" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID repo=$REPO rev=$REV"
command -v zstd >/dev/null || { echo "zstd CLI is required for validation" >&2; exit 1; }

# ---- dataset card + LICENSE: license evidence ---------------------------------------
for name in README.md LICENSE; do
  dest="$DOWNLOAD_DIR/$name"
  if [ ! -s "$dest" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$dest.part"
    curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
      --max-time 300 --max-filesize 1000000 --user-agent "$UA" --output "$dest.part" "$RAW_BASE/$name"
    mv "$dest.part" "$dest"
  fi
done
python3 -I - "$DOWNLOAD_DIR/README.md" "$DOWNLOAD_DIR/LICENSE" <<'PY'
import sys
card = open(sys.argv[1], encoding="utf-8").read()
lic = open(sys.argv[2], encoding="utf-8").read()
for needle in ("license: cc-by-4.0", "zenodo.org/records/3371780", "`f0_by_string` | list of 6 lists of `{t, hz}`",
               "voiced frames only", "Fixes baked into `notes`.", "License: CC-BY 4.0"):
    if needle not in card:
        raise SystemExit(f"dataset card no longer contains {needle!r}")
for needle in ("Creative Commons Attribution 4.0 International", "GuitarSet v1.1.0", "Attribution"):
    if needle not in lic:
        raise SystemExit(f"LICENSE no longer contains {needle!r}")
print("license_validation=ok license=CC-BY-4.0")
PY

# ---- pinned byte ranges --------------------------------------------------------------
total=0
fetched=0
while IFS=$'\t' read -r local_name path rstart rend size kind rg nvals sha; do
  case "$local_name" in ''|'#'*) continue ;; esac
  dest="$DOWNLOAD_DIR/$local_name"
  total=$((total + size))
  if [ -s "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I -B "$GSF0" check "$RESOURCES_TSV" "$local_name" "$dest" >/dev/null; then
      continue
    fi
    echo "cached $local_name failed its check; re-downloading"
    rm -f "$dest"
  fi
  rm -f "$dest.part"
  # small byte range (<= 340 KB); a server ignoring Range (full files are 400+ MB) would
  # exceed --max-filesize. curl also applies --max-filesize to the HF 302 redirect body
  # (~1 KB Content-Length), so the cap has a 1 MiB floor; the exact size is checked below.
  cap=$((size + 1))
  [ "$cap" -lt 1048576 ] && cap=1048576
  curl --fail --location --silent --show-error \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize "$cap" \
    --range "$rstart-$((rend - 1))" \
    --user-agent "$UA" --output "$dest.part" "$FILE_BASE/$path"
  python3 -I -B "$GSF0" check "$RESOURCES_TSV" "$local_name" "$dest.part"
  mv "$dest.part" "$dest"
  fetched=$((fetched + 1))
done < "$RESOURCES_TSV"
echo "[$(date -Is)] ranges present: pinned_bytes=$total newly_fetched=$fetched"

# ---- semantic validation: decode every row group ---------------------------------------
python3 -I -B "$GSF0" validate "$RESOURCES_TSV" "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID pinned_bytes=$total (+ card and LICENSE)"
