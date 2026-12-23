#!/usr/bin/env bash
# Download the 103 RIPL-4 bskg3-comb zXXX.tab isotopic-chain tables (z008..z110), the format
# readme and LICENSE.md from raw.githubusercontent.com, pinned to RIPL-4 commit ef97ec77.
# Every file is checked against its pinned size and git blob SHA-1 (from the commit tree) and,
# where pinned, SHA-256; then a semantic check parses banners and the license grant.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="iaea_ripl4_bskg3_comb_spin_parity_level_density_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ripl4/1.0"
COMMIT="ef97ec77008f2728da708221abfacf4ad01ef08a"
RAW="https://raw.githubusercontent.com/IAEA-NDS/RIPL-4/$COMMIT"
TAB_DIR="densities/total/bskg3-comb"

# name|path|size|git_blob_sha1|sha256
DOCS=(
  "LICENSE.md|LICENSE.md|846|fc9ce6a7b9fe7ced0f40291d6ad95ddd42c792f5|3b194824a30d3f5d01e5003d48d3e83b1574bbb55425f08aef2faf79c23ac287"
  "bskg3-comb-tab.readme|$TAB_DIR/bskg3-comb-tab.readme|3217|5a9ab22cb20ac410003bd7544d812e486b460491|27e0a17ed0b5d109bf870a82310e965950b8fab64fe5e61f191bbbce6980687d"
)

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT commit=$COMMIT"

blob_sha1() { { printf 'blob %d\0' "$(stat -c %s "$1")"; cat "$1"; } | sha1sum | cut -d' ' -f1; }
file_ok() {  # path size blob sha256
  [ -f "$1" ] && [ "$(stat -c %s "$1")" = "$2" ] && [ "$(blob_sha1 "$1")" = "$3" ] \
    && { [ "$4" = "-" ] || [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$4" ]; }
}

fetch() {  # name path size blob sha256
  local name="$1" path="$2" size="$3" blob="$4" sha="$5" out="$DL/$1"
  if file_ok "$out" "$size" "$blob" "$sha"; then
    echo "cache_hit $name"
    return 0
  fi
  rm -f "$out"
  if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then rm -f "$out.part"; fi
  curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" -o "$out.part" "$RAW/$path"
  if ! file_ok "$out.part" "$size" "$blob" "$sha"; then
    echo "FATAL: $name failed size/git-blob/sha256 check (size $(stat -c %s "$out.part"), expected $size)" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  echo "fetched $name bytes=$size git_blob=$blob"
}

for entry in "${DOCS[@]}"; do
  IFS='|' read -r name path size blob sha <<<"$entry"
  fetch "$name" "$path" "$size" "$blob" "$sha"
done

n=0
while IFS=$'\t' read -r name size blob sha; do
  case "$name" in '#'*|'') continue ;; esac
  fetch "$name" "$TAB_DIR/$name" "$size" "$blob" "$sha"
  n=$((n + 1))
done < "$RECIPE_DIR/scripts/files.tsv"
[ "$n" -eq 103 ] || { echo "FATAL: expected 103 tab files, got $n" >&2; exit 1; }

(cd "$DL" && sha256sum LICENSE.md bskg3-comb-tab.readme z*.tab) > "$LOG_DIR/sha256sums.latest.txt"
python3 -I "$RECIPE_DIR/scripts/check_download.py" "$DL"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$((n + 2)) bytes=$(du -sb "$DL" | cut -f1)"
