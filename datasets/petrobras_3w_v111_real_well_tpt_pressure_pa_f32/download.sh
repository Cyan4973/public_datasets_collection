#!/usr/bin/env bash
# Fetch the 1,019 pinned real-well 3W v1.1.1 instance CSVs (sources.tsv) plus
# the small license/config/citation files from raw.githubusercontent.com at the
# pinned commit of tag v1.22.3. Every CSV is checked for exact byte size, the
# expected 10-column header, and its pinned git blob SHA-1.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="petrobras_3w_v111_real_well_tpt_pressure_pa_f32"
COMMIT="d0c412a39809f620a7eb268153f2c89bb537c807"
BASE_URL="https://raw.githubusercontent.com/petrobras/3W/$COMMIT"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CSV_DIR="$DOWNLOAD_DIR/csv"
META_DIR="$DOWNLOAD_DIR/meta"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-petrobras-3w-download/1.0"
EXPECTED_HEADER="timestamp,P-PDG,P-TPT,T-TPT,P-MON-CKP,T-JUS-CKP,P-JUS-CKGL,T-JUS-CKGL,QGL,class"
EXPECTED_FILES=1019
EXPECTED_BYTES=1672272046

mkdir -p "$CSV_DIR" "$META_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

fetch() {
  # fetch <url> <target>: resumable, stall-bounded (no hard max-time)
  local url="$1" target="$2"
  curl --globoff --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --continue-at - --user-agent "$UA" \
    --output "$target.part" "$url"
  mv "$target.part" "$target"
}

# Small metadata files, pinned by SHA-256 (license text, column/unit config,
# dataset release notes, citation).
while read -r name sha path; do
  target="$META_DIR/$name"
  if [[ ! -s "$target" ]]; then
    echo "fetch meta $path"
    fetch "$BASE_URL/$path" "$target"
  fi
  actual="$(sha256sum "$target" | awk '{print $1}')"
  if [[ "$actual" != "$sha" ]]; then
    echo "SHA-256 mismatch for $path: expected=$sha actual=$actual" >&2
    rm -f "$target"
    exit 1
  fi
done <<'EOF'
LICENSE-CC-BY 7e7170e3cebf88a9f60c7b8421418323c09304da1af4d5e90f4da1dc1c8a2661 dataset/LICENSE-CC-BY
dataset.ini ff6f1c9bf4776ce09ad8ed9c20b7c16941006c7b42d8d5eac050fc530203633f dataset/dataset.ini
dataset_README.md 6273b2263c5d323c1c3f86d6fbdfc18ffb1689cc6ca208bd77a39b2550656797 dataset/README.md
README.md 1260b54aa25ff345459e02a4368fa3f209336e97970025283fe9c191327297e8 README.md
CITATION.cff 3f08961d0a73fc3593f24b8d9f96b80495ab51b2b113994c4d67c63210721fa7 CITATION.cff
EOF
grep -q '^P-TPT = Pressure at the TPT \[Pa\]' "$META_DIR/dataset.ini"
grep -q '^DATASET = 1.1.1' "$META_DIR/dataset.ini"
grep -q 'Creative Commons Attribution 4.0 International License' "$META_DIR/README.md"

count=0
bytes=0
fetched=0
while IFS=$'\t' read -r event_class instance source_path size_bytes blob_sha1; do
  [[ "$event_class" != "event_class" ]] || continue
  [[ "$source_path" =~ ^dataset/[0-9]/WELL-[0-9]{5}_[0-9]{14}\.csv$ ]] || {
    echo "unexpected source path in sources.tsv: $source_path" >&2
    exit 1
  }
  target="$CSV_DIR/$event_class/$instance.csv"
  mkdir -p "$CSV_DIR/$event_class"
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]]; then
    :
  else
    rm -f "$target"
    if [[ -s "$target.part" && "$(stat -c %s "$target.part")" -gt "$size_bytes" ]]; then
      rm -f "$target.part"
    fi
    fetch "$BASE_URL/$source_path" "$target"
    fetched=$((fetched + 1))
    sleep 0.2
  fi
  actual_size="$(stat -c %s "$target")"
  if [[ "$actual_size" != "$size_bytes" ]]; then
    echo "size mismatch $source_path expected=$size_bytes actual=$actual_size" >&2
    rm -f "$target"
    exit 1
  fi
  header="$(head -n 1 "$target")"
  if [[ "$header" != "$EXPECTED_HEADER" ]]; then
    echo "unexpected CSV header in $source_path: $header" >&2
    rm -f "$target"
    exit 1
  fi
  count=$((count + 1))
  bytes=$((bytes + actual_size))
  if (( count % 100 == 0 )); then
    echo "[$(date -Is)] progress files=$count bytes=$bytes fetched_this_run=$fetched"
  fi
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "unexpected total bytes $bytes" >&2; exit 1; }

# Content identity: git blob SHA-1 of every CSV must match the pinned tree.
python3 -I "$RECIPE_DIR/scripts/petrobras_tpt.py" check-blobs \
  --sources "$RECIPE_DIR/sources.tsv" --csv-dir "$CSV_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_this_run=$fetched"
