#!/usr/bin/env bash
# Fetch the 11 pinned Unvanquished 0.56.2 release map packages (map-<name>_<ver>.dpk)
# listed in files.tsv from https://dl.unvanquished.net/pkg/.
# Each file is resumable (curl -C -, stall-based abort, no --max-time), then checked
# against its pinned size and official md5 (release pkg/md5sums), and semantically
# validated by scripts/validate_dpk.py (central-directory sha256, BSP member CRC32/size,
# IBSP magic + version 46, drawverts lump % 44, about file + README licence phrase).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="unvanquished_q3map2_bsp_drawvert_x_f32"
BASE_URL="https://dl.unvanquished.net/pkg"
FILES_TSV="$RECIPE_DIR/files.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-unvanquished-maps/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

size_md5_ok() {
  # size_md5_ok <path> <size> <md5>
  local f="$1" size="$2" md5="$3"
  [ -s "$f" ] || return 1
  [ "$(wc -c < "$f" | tr -d ' ')" = "$size" ] || return 1
  printf '%s  %s\n' "$md5" "$f" | md5sum --check --status || return 1
  return 0
}

count=0
fetched=0
total_bytes=0
: > "$DOWNLOAD_DIR/SHA256SUMS.part"
while IFS=$'\t' read -r map version dpk size md5 _rest; do
  case "$map" in ''|'#'*) continue ;; esac
  case "$dpk" in
    map-*_*.dpk) ;;
    *) echo "FATAL: unexpected pinned file name: $dpk" >&2; exit 1 ;;
  esac
  out="$DOWNLOAD_DIR/$dpk"
  if ! size_md5_ok "$out" "$size" "$md5"; then
    rm -f "$out"
    # A .part larger than the pinned size cannot be resumed; restart it.
    if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -gt "$size" ]; then
      rm -f "$out.part"
    fi
    # A complete .part left by an interrupted run (curl done, mv not) needs no request.
    if ! size_md5_ok "$out.part" "$size" "$md5"; then
      echo "fetch $dpk ($size bytes)"
      curl --fail --silent --show-error --location \
        --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" "$BASE_URL/$dpk"
    fi
    if ! size_md5_ok "$out.part" "$size" "$md5"; then
      echo "FATAL: $dpk failed pinned size/md5 check (removing partial file)" >&2
      rm -f "$out.part"
      exit 1
    fi
    mv "$out.part" "$out"
    fetched=$((fetched + 1))
  fi
  python3 -I "$RECIPE_DIR/scripts/validate_dpk.py" "$FILES_TSV" "$out"
  sha256sum "$out" | sed "s#  .*/#  #" >> "$DOWNLOAD_DIR/SHA256SUMS.part"
  count=$((count + 1))
  total_bytes=$((total_bytes + size))
done < "$FILES_TSV"

if [ "$count" -ne 11 ]; then
  echo "FATAL: expected 11 pinned map packages, validated $count" >&2
  exit 1
fi
mv "$DOWNLOAD_DIR/SHA256SUMS.part" "$DOWNLOAD_DIR/SHA256SUMS"
echo "validated_files=$count fetched_now=$fetched total_bytes=$total_bytes"
echo "sha256 of validated files recorded in downloads/$DATASET_ID/SHA256SUMS:"
cat "$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
