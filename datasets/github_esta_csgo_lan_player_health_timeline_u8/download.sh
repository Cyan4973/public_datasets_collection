#!/usr/bin/env bash
# Fetch the 680 ESTA LAN parsed demos (data/lan/*.json.xz) plus LICENSE and
# README at the pinned commit, and validate every payload:
#   size, git blob SHA-1 (content address in the pinned git tree), xz magic,
#   full xz decode (stream CRC) to a JSON object that contains "gameRounds".
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_esta_csgo_lan_player_health_timeline_u8"
COMMIT="0e81f74d480689a83f6e1e90835c1eb6f7aa0de2"
RAW_BASE="https://raw.githubusercontent.com/pnxenopoulos/esta/$COMMIT"
LICENSE_SHA256="3dc5334601333bb95011d3543f8aeb817b9b815489d349d840e4fd77bac2c041"
README_SHA256="b89007d60a3d17cd5acf7e590337b79ca6145f18142c6dd33d149ad29840f932"
FILE_LIST="$RECIPE_DIR/lan_files.tsv"
FILE_LIST_SHA256="7a32e556bb9626d00f362a56e5b6687c8334d3359e9cd4538c16fb426968a988"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LAN_DIR="$DOWNLOAD_DIR/lan"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-esta/1.0"

mkdir -p "$LAN_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

printf '%s  %s\n' "$FILE_LIST_SHA256" "$FILE_LIST" | sha256sum --check --status || {
  echo "FATAL: lan_files.tsv does not match its pinned SHA-256" >&2; exit 1; }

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

fetch_small "$RAW_BASE/LICENSE" "$DOWNLOAD_DIR/LICENSE" "$LICENSE_SHA256"
fetch_small "$RAW_BASE/README.md" "$DOWNLOAD_DIR/README.md" "$README_SHA256"
head -1 "$DOWNLOAD_DIR/LICENSE" | grep -q '^Attribution-ShareAlike 4.0 International' || {
  echo "FATAL: LICENSE is not CC BY-SA 4.0" >&2; exit 1; }
grep -q '"Lan" contains 680 demos' "$DOWNLOAD_DIR/README.md" || {
  echo "FATAL: README does not describe the 680-demo LAN subset" >&2; exit 1; }
echo "license_ok=CC-BY-SA-4.0 readme_ok=1"

n_total=$(($(wc -l < "$FILE_LIST") - 1))
n=0
tail -n +2 "$FILE_LIST" | while IFS=$'\t' read -r name size sha1; do
  n=$((n + 1))
  out="$LAN_DIR/$name"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    continue
  fi
  if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -ge "$size" ]; then
    # complete (or oversized) leftover: resuming would 416; check size below
    echo "[$n/$n_total] leftover $name.part"
  else
  echo "[$n/$n_total] fetch $name size=$size"
  curl --fail --location --silent --show-error -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$out.part" "$RAW_BASE/data/lan/$name" < /dev/null
  fi
  got="$(stat -c %s "$out.part")"
  if [ "$got" != "$size" ]; then
    echo "FATAL: size mismatch for $name expected=$size got=$got" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
done

echo "[$(date -Is)] all files present; validating payloads"
python3 -I "$RECIPE_DIR/scripts/esta_hp.py" check-downloads \
  --file-list "$FILE_LIST" --lan-dir "$LAN_DIR" \
  --stamp-dir "$DOWNLOAD_DIR/validated" \
  --sha256sums "$DOWNLOAD_DIR/SHA256SUMS"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$LAN_DIR" | cut -f1)"
