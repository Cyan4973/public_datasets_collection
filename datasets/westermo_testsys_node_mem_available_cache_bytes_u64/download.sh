#!/usr/bin/env bash
# Fetch the 19 per-server CSVs, README.md and LICENSE of the Westermo test
# system performance data set at a pinned git commit from
# raw.githubusercontent.com. Each file is pinned by size and by its git blob
# SHA-1 (the object id committed in the pinned commit's tree), plus SHA-256
# when resources.tsv carries one. The CSVs are checked for an exact known header
# and a complete final line; the README is checked for the CC BY 4.0 statement.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="westermo_testsys_node_mem_available_cache_bytes_u64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

COMMIT="47e0ccdc10c30e86327d6eb828ed48d164469fd4"
RAW="https://raw.githubusercontent.com/westermo/test-system-performance-dataset/$COMMIT"
UA="openzl-public-datasets-westermo-testsys/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

check_pins() {  # path size git_blob_sha1 sha256(optional)
  python3 -I -B "$RECIPE_DIR/scripts/westermo_mem.py" checkfile \
    --file "$1" --size "$2" --git-blob-sha1 "$3" --sha256 "${4:-}" < /dev/null
}

fetch() {  # remote_path local_name size git_blob_sha1 sha256
  local rpath="$1" name="$2" size="$3" blob="$4" sha="${5:-}"
  local out="$DOWNLOAD_DIR/$name" url="$RAW/$rpath"
  if [[ "${FORCE_DOWNLOAD:-0}" == "1" ]]; then rm -f "$out" "$out.part"; fi
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$size" ]]; then
    echo "cache_hit $name"
  else
    rm -f "$out"
    local attempt=0 have
    while :; do
      have=0
      [[ -f "$out.part" ]] && have="$(stat -c %s "$out.part")"
      if (( have > size )); then
        echo "partial $name larger than expected ($have > $size); restarting"
        rm -f "$out.part"; have=0
      fi
      (( have == size )) && break
      attempt=$((attempt + 1))
      if (( attempt > 8 )); then
        echo "FATAL: giving up on $name after $((attempt - 1)) attempts at $have/$size bytes" >&2
        exit 1
      fi
      echo "[$(date -Is)] curl $name attempt=$attempt resume_from=$have expected=$size"
      curl --fail --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
        --no-progress-meter --user-agent "$UA" \
        --output "$out.part" "$url" < /dev/null \
        || echo "curl exit=$? for $name at $(stat -c %s "$out.part" 2>/dev/null || echo 0) bytes; resuming"
    done
    mv "$out.part" "$out"
  fi
  if ! check_pins "$out" "$size" "$blob" "$sha"; then
    echo "FATAL: $name failed pin check; removing" >&2
    rm -f "$out"
    exit 1
  fi
}

# 1. License evidence and documentation (pinned by git blob id).
fetch "LICENSE" "LICENSE" 18650 2f244ac814036ecd9ba9f69782e89ce6b1dca9eb 7e7170e3cebf88a9f60c7b8421418323c09304da1af4d5e90f4da1dc1c8a2661
fetch "README.md" "README.md" 16562 da318e0d312070eee54a89e536a8e9b92941bae9 871d353a3a73990e1873c44df662b5a532daa33ec47b5ec8e17ba012a8ceb114
grep -q '^Attribution 4.0 International' "$DOWNLOAD_DIR/LICENSE" \
  || { echo "FATAL: LICENSE is not CC BY 4.0 legal code" >&2; exit 1; }
grep -q 'This data set is licensed with the Creative Commons Attribution 4.0 International' "$DOWNLOAD_DIR/README.md" \
  || { echo "FATAL: README lacks the CC BY 4.0 statement" >&2; exit 1; }
grep -q 'node exporter' "$DOWNLOAD_DIR/README.md" \
  || { echo "FATAL: README lacks the node exporter provenance statement" >&2; exit 1; }
echo "license_ok CC-BY-4.0"

# 2. The 19 per-server CSVs.
n=0
while IFS=$'\t' read -r system file size blob sha; do
  [[ "$system" == "system" || -z "$system" ]] && continue
  fetch "data/$file" "$file" "$size" "$blob" "$sha"
  python3 -I -B "$RECIPE_DIR/scripts/westermo_mem.py" preflight --file "$DOWNLOAD_DIR/$file" < /dev/null
  n=$((n + 1))
done < "$RECIPE_DIR/resources.tsv"
[[ "$n" == "19" ]] || { echo "FATAL: expected 19 CSV resources, got $n" >&2; exit 1; }

# 3. Record SHA-256 of everything fetched (git blob SHA-1 is the upstream pin).
( cd "$DOWNLOAD_DIR" && sha256sum LICENSE README.md system-*.csv > SHA256SUMS.tmp && mv SHA256SUMS.tmp SHA256SUMS )
cat "$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$((n + 2))"
