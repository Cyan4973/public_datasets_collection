#!/usr/bin/env bash
# Fetch the 14 pinned GTDB reference-tree Newick files plus each release's
# MD5SUM file. Validates exact size, the pinned MD5, the MD5 listed in the
# release's own MD5SUM file, and Newick structure (balanced, ';'-terminated,
# one branch length per non-root node, all lengths finite and non-negative).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gtdb_bac120_ar_reference_tree_branch_length_f64"
BASE_URL="https://data.gtdb.ecogenomic.org/releases"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-gtdb-tree/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch() {
  local url="$1" out="$2"
  curl --fail --location --silent --show-error -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

total=0
while IFS='|' read -r series file rdir md5file size md5; do
  rel="${rdir#*/}"
  dest="$DOWNLOAD_DIR/$rel"
  mkdir -p "$dest"
  sums="$dest/$md5file"
  if [ ! -s "$sums" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$sums" "$sums.part"
    curl --fail --location --silent --show-error --retry 5 --retry-delay 3 --retry-all-errors \
      --max-time 120 --max-filesize 1000000 --user-agent "$UA" \
      --output "$sums.part" "$BASE_URL/$rdir/$md5file"
    mv "$sums.part" "$sums"
  fi
  listed="$(awk -v f="$file" '{n=$2; sub(/^\.\//,"",n); if (n==f) print tolower($1)}' "$sums")"
  if [ "$listed" != "$md5" ]; then
    echo "FATAL: $rdir/$md5file lists md5='$listed' for $file, pinned $md5" >&2
    exit 1
  fi

  out="$dest/$file"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $rel/$file"
  else
    [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$out.part"
    echo "fetch $BASE_URL/$rdir/$file expected_bytes=$size"
    fetch "$BASE_URL/$rdir/$file" "$out"
  fi
  actual="$(wc -c < "$out" | tr -d ' ')"
  if [ "$actual" != "$size" ]; then
    echo "FATAL: size mismatch $rel/$file expected=$size actual=$actual" >&2
    mv "$out" "$out.bad"
    exit 1
  fi
  got="$(md5sum "$out" | awk '{print $1}')"
  if [ "$got" != "$md5" ]; then
    echo "FATAL: md5 mismatch $rel/$file expected=$md5 actual=$got" >&2
    mv "$out" "$out.bad"
    exit 1
  fi
  total=$((total + actual))
  echo "ok $rel/$file bytes=$actual md5=$got series=$series"
done < <(python3 -I "$RECIPE_DIR/scripts/trees.py")

# Semantic validation: every tree must parse as a complete Newick tree.
python3 -I "$RECIPE_DIR/scripts/gtdb_trees.py" check-downloads --data-root "$DATA_ROOT"

echo "download_total_tree_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
