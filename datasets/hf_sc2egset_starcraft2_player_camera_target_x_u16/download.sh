#!/usr/bin/env bash
# Fetch the 45 pinned SC2EGSet tournament replaypack zips (every per-tournament
# pack <= 160,000,000 bytes at HF revision 263db096, listed in packs.tsv) plus
# the License file, then validate every payload: size, sha256 (HF LFS oid),
# zip structure (<pack>_data.zip + <pack>_summary.json) and a summary JSON
# with Summary.gameVersions.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_sc2egset_starcraft2_player_camera_target_x_u16"
REV="263db0964102b1dc820589132629686e1ab654a8"
BASE="https://huggingface.co/datasets/Kaszanas/SC2EGSet/resolve/$REV"
PACKS="$RECIPE_DIR/packs.tsv"
PACKS_SHA256="eeb0847b2029812d76f4cbc174247c9c7cade96927abc9d8eeb50eeb0e4dacc3"
LICENSE_SHA256="9e5f1b3c610b9c2da5c313bf81d577a7d1acec686bdb0384edefa6df0f90cd94"
README_SHA256="1ae7a102a724d4095920b38f3afb6b9705b2b3d46db4788a83933053a24f28fc"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PACK_DIR="$DOWNLOAD_DIR/packs"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-sc2egset/1.0"

mkdir -p "$PACK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID rev=$REV"

printf '%s  %s\n' "$PACKS_SHA256" "$PACKS" | sha256sum --check --status || {
  echo "FATAL: packs.tsv does not match its pinned SHA-256" >&2; exit 1; }

fetch_small() {
  local url="$1" out="$2" sha="$3"
  if [ ! -s "$out" ] || ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    rm -f "$out" "$out.part"
    curl --fail --silent --show-error --location --retry 5 --retry-delay 2 \
      --max-time 120 --max-filesize 1000000 --user-agent "$UA" \
      --output "$out.part" "$url"
    mv "$out.part" "$out"
  fi
  printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status || {
    echo "FATAL: SHA-256 mismatch for $out" >&2; exit 1; }
}

fetch_small "$BASE/License" "$DOWNLOAD_DIR/License" "$LICENSE_SHA256"
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/README.md" "$README_SHA256"
head -1 "$DOWNLOAD_DIR/License" | grep -q '^Attribution 4.0 International' || {
  echo "FATAL: License is not CC BY 4.0" >&2; exit 1; }
grep -q '^license: cc-by-4.0' "$DOWNLOAD_DIR/README.md" || {
  echo "FATAL: README card does not declare cc-by-4.0" >&2; exit 1; }
echo "license_ok=CC-BY-4.0"

n_total=$(($(wc -l < "$PACKS") - 1))
n=0
while IFS=$'\t' read -r name size sha; do
  n=$((n + 1))
  out="$PACK_DIR/$name.zip"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "[$n/$n_total] present $name"
    continue
  fi
  if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -ge "$size" ]; then
    echo "[$n/$n_total] leftover $name.part"
  else
    echo "[$n/$n_total] fetch $name size=$size"
    curl --fail --location --silent --show-error -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$BASE/$name.zip" < /dev/null
  fi
  got="$(stat -c %s "$out.part")"
  if [ "$got" != "$size" ]; then
    echo "FATAL: size mismatch for $name expected=$size got=$got" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
done < <(tail -n +2 "$PACKS")

echo "[$(date -Is)] all packs present; validating payloads"
python3 -I "$RECIPE_DIR/scripts/sc2cam.py" check-downloads \
  --packs "$PACKS" --pack-dir "$PACK_DIR" \
  --sha256sums "$DOWNLOAD_DIR/SHA256SUMS"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$PACK_DIR" | cut -f1)"
