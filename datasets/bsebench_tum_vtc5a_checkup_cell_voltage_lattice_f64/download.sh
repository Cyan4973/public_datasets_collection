#!/usr/bin/env bash
# Fetch the 198 valid CU_Dynamic check-up MAT files of the TUM VTC5A ageing
# study (Wildfeuer et al. 2023, mediaTUM 10.14459/2023MP1713382) from the
# BSEBench Hugging Face raw mirror at a pinned git revision, plus the upstream
# Readme/update readme, the mirror card and provenance JSON, the upstream
# checksums.sha256 and the mirror tree listing of CU_Dynamic. Every MAT file
# is checked against its pinned size and SHA-256 (selection.tsv, which equals
# both the HF LFS oid and the upstream checksums.sha256 entry) and then
# structurally decoded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bsebench_tum_vtc5a_checkup_cell_voltage_lattice_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="45f98f1a2b38b304db6348fb510249b6d0c8590d"
HF_REPO="bsebench-org/tum-wildfeuer-vtc5a-aging-2023-raw"
RESOLVE="https://huggingface.co/datasets/$HF_REPO/resolve/$REVISION"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FILES_DIR="$DOWNLOAD_DIR/files"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
EXCLUDED="$RECIPE_DIR/excluded.tsv"
PARSER="$RECIPE_DIR/scripts/tum_cu_mat.py"
mkdir -p "$FILES_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

python3 -I "$PARSER" selftest

check_identity() {
  local path="$1" size="$2" sha="$3"
  [[ -f "$path" ]] || return 1
  [[ "$(stat -c %s "$path")" == "$size" ]] || return 1
  [[ "$(sha256sum "$path" | awk '{print $1}')" == "$sha" ]] || return 1
}

# Small metadata/evidence files: bounded single requests.
fetch_small() {
  local target="$1" url="$2"
  local part="$target.part"
  rm -f "$part"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 \
    --max-time 300 --max-filesize 5000000 \
    --user-agent "openzl-public-datasets/1.0" --output "$part" "$url"
  [[ -s "$part" ]] || { echo "empty response for $url" >&2; exit 1; }
  mv "$part" "$target"
}

fetch_pinned_small() {
  local target="$1" url="$2" size="$3" sha="$4"
  if check_identity "$target" "$size" "$sha"; then
    echo "reuse $(basename "$target")"
    return
  fi
  fetch_small "$target" "$url"
  check_identity "$target" "$size" "$sha" \
    || { echo "identity mismatch for $(basename "$target") from $url" >&2; exit 1; }
  echo "fetched $(basename "$target") bytes=$size"
}

# MAT payloads: resumable, stall-bounded rather than time-bounded.
fetch_large() {
  local target="$1" url="$2" size="$3" sha="$4"
  if check_identity "$target" "$size" "$sha"; then
    return
  fi
  rm -f "$target"
  local part="$target.part" attempt have
  for attempt in 1 2 3 4 5 6 7 8; do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > size )); then
      echo "partial file larger than expected; restarting $(basename "$target")"
      rm -f "$part"
      have=0
    fi
    if (( have < size )); then
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "openzl-public-datasets/1.0" --output "$part" "$url" || {
          echo "curl attempt $attempt failed for $(basename "$target") (have $(stat -c %s "$part" 2>/dev/null || echo 0) of $size bytes)"
          sleep $((attempt * 5))
          continue
        }
    fi
    if check_identity "$part" "$size" "$sha"; then
      mv "$part" "$target"
      echo "fetched $(basename "$target") bytes=$size"
      return
    fi
    echo "identity mismatch after attempt $attempt for $(basename "$target"); restarting from zero"
    rm -f "$part"
  done
  echo "failed to fetch a valid copy of $url" >&2
  exit 1
}

# Evidence and provenance files (all hash-pinned).
fetch_pinned_small "$DOWNLOAD_DIR/Readme.txt" \
  "$RESOLVE/source/m1713382/Data_publication/Readme.txt" 8292 \
  22e8609a8dfabf70784d4bc418a427a8b222f4ca3c0ed5d69f6b777df1ee292e
fetch_pinned_small "$DOWNLOAD_DIR/Readme_update.txt" \
  "$RESOLVE/source/m1734374/Readme_update.txt" 2552 \
  63d02ea18dbf822769caa214c0ca2e2c7210b1d50129b85e4b67c9985b4a090a
fetch_pinned_small "$DOWNLOAD_DIR/mirror_README.md" "$RESOLVE/README.md" 3170 \
  6ce03bb66ffba6eb13f2ef9e5883a2867c4a1741b7986360b211a929ba167a33
fetch_pinned_small "$DOWNLOAD_DIR/BSEBENCH_SOURCE.json" "$RESOLVE/BSEBENCH_SOURCE.json" 2608 \
  c12962f2d09911389a08ad9f20d0612cf7d0da4189040718ac1937c3a4c8a8ce
fetch_pinned_small "$DOWNLOAD_DIR/checksums.sha256" \
  "$RESOLVE/source/m1713382/checksums.sha256" 1146246 \
  f5ce50f798cc4f27bdbdbe4b0500bbba053091cdbb7b7add9ceb3ea014631f64
# Tree listing: not hash-pinned (API serialization may change); checked semantically in preflight.
fetch_small "$DOWNLOAD_DIR/hf_tree_CU_Dynamic_$REVISION.json" \
  "https://huggingface.co/api/datasets/$HF_REPO/tree/$REVISION/source/m1713382/Data_publication/CU_Dynamic?recursive=true"

total=0
count=0
while IFS=$'\t' read -r seq cu_folder cell_id measurement_no cu_label repo_path size sha; do
  if [[ ! "$repo_path" =~ ^source/m1713382/Data_publication/CU_Dynamic/CU[0-9]{3}/[A-Za-z0-9._-]+\.mat$ ]]; then
    echo "unexpected repo path: $repo_path" >&2
    exit 1
  fi
  fetch_large "$FILES_DIR/${cu_folder}_${cell_id}_${measurement_no}.mat" "$RESOLVE/$repo_path" "$size" "$sha"
  total=$((total + size))
  count=$((count + 1))
  (( count % 20 == 0 )) && echo "[$(date -Is)] $count files, $total bytes"
done < <(tail -n +2 "$SELECTION")
[[ "$count" == "198" ]] || { echo "selection row count changed: $count" >&2; exit 1; }
[[ "$total" == "379202316" ]] || { echo "source byte total changed: $total" >&2; exit 1; }

python3 -I "$PARSER" preflight \
  --selection "$SELECTION" --excluded "$EXCLUDED" --downloads "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
