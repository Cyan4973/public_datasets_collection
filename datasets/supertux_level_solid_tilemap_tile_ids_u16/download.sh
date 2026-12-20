#!/usr/bin/env bash
# Fetch the pinned SuperTux level files (.stl) listed in files.tsv from
# raw.githubusercontent.com at commit 12c499b8bdc5bb6158f819d61e2db105f82a4b08.
# Every file is checked against its pinned size, SHA-256 and git blob SHA-1,
# and must be a version-3 (supertux-level ...) document with a (license ...).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="supertux_level_solid_tilemap_tile_ids_u16"
COMMIT="12c499b8bdc5bb6158f819d61e2db105f82a4b08"
RAW_BASE="https://raw.githubusercontent.com/SuperTux/supertux/$COMMIT/data/levels"
FILES_TSV="$RECIPE_DIR/files.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID/levels"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-supertux-levels/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

check_file() {
  # check_file <path> <size> <git_blob_sha1> <sha256>
  local f="$1" size="$2" blob="$3" sha="$4"
  [ -s "$f" ] || return 1
  [ "$(wc -c < "$f" | tr -d ' ')" = "$size" ] || return 1
  printf '%s  %s\n' "$sha" "$f" | sha256sum --check --status || return 1
  # git blob id = sha1("blob <size>\0" + content)
  [ "$( { printf 'blob %s\0' "$size"; cat "$f"; } | sha1sum | cut -d' ' -f1)" = "$blob" ] || return 1
  head -c 64 "$f" | grep -q '^(supertux-level' || return 1
  grep -q '^  (version 3)' "$f" || return 1
  grep -q '^  (license "' "$f" || return 1
  return 0
}

count=0
fetched=0
total_bytes=0
while IFS=$'\t' read -r rel size blob sha; do
  case "$rel" in ''|'#'*) continue ;; esac
  case "$rel" in
    world1/*.stl|world2/*.stl|bonus1/*.stl|revenge_in_redmond/*.stl|misc/*.stl) ;;
    *) echo "FATAL: pinned path outside declared scope: $rel" >&2; exit 1 ;;
  esac
  out="$DOWNLOAD_DIR/$rel"
  mkdir -p "$(dirname "$out")"
  if ! check_file "$out" "$size" "$blob" "$sha"; then
    rm -f "$out" "$out.part"
    curl --fail --silent --show-error --location \
      --retry 8 --retry-delay 3 --retry-all-errors \
      --connect-timeout 30 --max-time 300 --max-filesize 5000000 \
      --user-agent "$UA" --output "$out.part" "$RAW_BASE/$rel"
    mv "$out.part" "$out"
    if ! check_file "$out" "$size" "$blob" "$sha"; then
      echo "FATAL: $rel failed size/sha256/git-blob/format validation" >&2
      exit 1
    fi
    fetched=$((fetched + 1))
  fi
  count=$((count + 1))
  total_bytes=$((total_bytes + size))
done < "$FILES_TSV"

if [ "$count" -ne 110 ]; then
  echo "FATAL: expected 110 pinned level files, validated $count" >&2
  exit 1
fi
echo "validated_files=$count fetched_now=$fetched total_bytes=$total_bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
