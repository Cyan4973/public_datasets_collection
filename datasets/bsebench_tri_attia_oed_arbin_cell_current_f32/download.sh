#!/usr/bin/env bash
# Fetch the 188 pinned per-cell Arbin CSVs of the TRI/Stanford/MIT closed-loop
# fast-charging optimization rounds Batch_oed_0..3 (Attia et al. 2020) from the
# BSEBench Hugging Face raw mirror of data.matr.io at a fixed git revision,
# plus the mirror card, source record, the TRI platform's license configuration
# and the checksum list used as license and integrity evidence. Every CSV is checked against its pinned size and SHA-256
# (which must also match the mirror's SHA256SUMS.txt), then its header and
# first rows are parsed as float32 Current values.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bsebench_tri_attia_oed_arbin_cell_current_f32"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="d708eaba2379fdb87839e05e080073de012f5815"
HF_REPO="bsebench-org/tri-attia-fast-charge-2020-raw"
RESOLVE="https://huggingface.co/datasets/$HF_REPO/resolve/$REVISION"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FILES_DIR="$DOWNLOAD_DIR/files"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
EXPECTED_FILES=188
EXPECTED_BYTES=2597377802
mkdir -p "$FILES_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

python3 -I "$RECIPE_DIR/scripts/attia_current.py" selftest

check_identity() {
  local path="$1" size="$2" sha="$3"
  [[ -f "$path" ]] || return 1
  [[ "$(stat -c %s "$path")" == "$size" ]] || return 1
  [[ "$(sha256sum "$path" | awk '{print $1}')" == "$sha" ]] || return 1
}

fetch_small() {
  local target="$1" url="$2" size="$3" sha="$4"
  if check_identity "$target" "$size" "$sha"; then echo "reuse $(basename "$target")"; return; fi
  rm -f "$target.part"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 \
    --max-time 300 --max-filesize 5000000 \
    --user-agent "openzl-public-datasets/1.0" --output "$target.part" "$url"
  check_identity "$target.part" "$size" "$sha" || { echo "identity mismatch for $url" >&2; exit 1; }
  mv "$target.part" "$target"
  echo "fetched $(basename "$target") bytes=$size"
}

# CSV payloads: resumable, stall-bounded rather than time-bounded.
fetch_large() {
  local target="$1" url="$2" size="$3" sha="$4"
  if check_identity "$target" "$size" "$sha"; then
    echo "reuse $(basename "$target") bytes=$size"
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
      echo "fetched $(basename "$target") bytes=$size sha256=$sha"
      return
    fi
    echo "identity mismatch after attempt $attempt for $(basename "$target"); restarting from zero"
    rm -f "$part"
  done
  echo "failed to fetch a valid copy of $url" >&2
  exit 1
}

# Evidence files, pinned by size and SHA-256 at this revision.
fetch_small "$DOWNLOAD_DIR/mirror_README.md" "$RESOLVE/README.md" 2820 \
  44b7f8e81fae6ae3adc6d06b599dcf05df8b3b7aaae1ded836e99ee844ee0295
fetch_small "$DOWNLOAD_DIR/BSEBENCH_SOURCE.json" "$RESOLVE/BSEBENCH_SOURCE.json" 2303 \
  febfb428f064cc56d0df6eca36a2d6743929b76fe7f7b94eebf63e6424f01c88
fetch_small "$DOWNLOAD_DIR/SHA256SUMS.txt" "$RESOLVE/SHA256SUMS.txt" 97728 \
  277a8ed8e67587009f1709e49197f78fd96cf3b7b6fdff8fb645beca50fdfe33
# The upstream platform's own license configuration, as captured by the mirror;
# byte-identical on 2026-12-20 to https://data.matr.io/1/api/v1/edp/configuration.
fetch_small "$DOWNLOAD_DIR/tri_edp_configuration.json" "$RESOLVE/verification/tri_edp_configuration.json" 499 \
  5951a23990ba68fb1b453c27dc843bbfc8507f7cafa71c667b15281099f0842a
grep -q '^license: cc-by-4.0$' "$DOWNLOAD_DIR/mirror_README.md" || { echo "mirror card lost its license line" >&2; exit 1; }
grep -q '"spdx": "CC-BY-4.0"' "$DOWNLOAD_DIR/BSEBENCH_SOURCE.json" || { echo "source record lost its license" >&2; exit 1; }
grep -qF '"license": {"label": "CC BY 4"' "$DOWNLOAD_DIR/tri_edp_configuration.json" || { echo "TRI EDP configuration lost its license label" >&2; exit 1; }

total=0
count=0
while IFS=$'\t' read -r sample_id batch channel test_date repo_path size sha; do
  [[ "$repo_path" =~ ^source_files/data_csv/Batch_oed_[0-3]/[0-9-]+_oed_[0-3]_CH[0-9]+\.csv$ ]] \
    || { echo "unexpected repo path $repo_path" >&2; exit 1; }
  grep -qxF "$sha  $repo_path" "$DOWNLOAD_DIR/SHA256SUMS.txt" \
    || { echo "selection sha256 not in mirror SHA256SUMS.txt for $repo_path" >&2; exit 1; }
  mkdir -p "$FILES_DIR/$batch"
  fetch_large "$FILES_DIR/$batch/$(basename "$repo_path")" "$RESOLVE/$repo_path" "$size" "$sha"
  total=$((total + size))
  count=$((count + 1))
done < <(tail -n +2 "$SELECTION")
[[ "$count" == "$EXPECTED_FILES" ]] || { echo "selection row count changed: $count" >&2; exit 1; }
[[ "$total" == "$EXPECTED_BYTES" ]] || { echo "source byte total changed: $total" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/attia_current.py" preflight --selection "$SELECTION" --downloads "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
