#!/usr/bin/env bash
# Download the pinned CoilStellaration inputs from Hugging Face (commit pinned):
#   * metrics/part-0.parquet (1715 coilset metrics objects), whole file, resumable
#   * leading byte range + footer of each `results` parquet file (only the bytes
#     that hold the regcoil_metrics_id / desc_metrics_id columns)
#   * the dataset card (license evidence)
# Every resource is checked against its pinned size and SHA-256, plus parquet structure.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_coilstellaration_coilset_field_error_curvature_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="proxima-fusion/coilstellaration"
REV="518e95068887fb4a539f01cd5a319b42c27f355b"
FILE_BASE="https://huggingface.co/datasets/$REPO/resolve/$REV"
CARD_URL="https://huggingface.co/datasets/$REPO/raw/$REV/README.md"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
UA="openzl-public-datasets-coilstellaration/1.0"

mkdir -p "$DOWNLOAD_DIR/metrics" "$DOWNLOAD_DIR/results" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID rev=$REV"

# ---- dataset card: license evidence ------------------------------------------------
CARD="$DOWNLOAD_DIR/README.dataset_card.md"
if [ ! -s "$CARD" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$CARD.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$CARD.part" "$CARD_URL"
  mv "$CARD.part" "$CARD"
fi
python3 -I - "$CARD" <<'PY'
import sys
card = open(sys.argv[1], encoding="utf-8").read()
if "license: mit" not in card or "**License:** MIT" not in card:
    raise SystemExit("dataset card no longer states the MIT license")
for needle in ("config_name: metrics", "metrics/part-*.parquet", "desc_metrics_id", "regcoil_metrics_id", "343,272"):
    if needle not in card:
        raise SystemExit(f"dataset card no longer documents {needle!r}")
print("card_validation=ok license=mit")
PY

# ---- payload validation --------------------------------------------------------------
validate() {  # local_name path size sha
  python3 -I - "$RECIPE_DIR/scripts" "$1" "$2" "$3" "$4" <<'PY'
import hashlib, os, sys
sys.path.insert(0, sys.argv[1])
import minipq
name, path, size, sha = sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
actual = os.path.getsize(path)
if actual != size:
    raise SystemExit(f"{name}: size {actual} != pinned {size}")
h = hashlib.sha256()
with open(path, "rb") as fh:
    head = fh.read(4)
    fh.seek(0)
    while block := fh.read(16 << 20):
        h.update(block)
    if h.hexdigest() != sha:
        raise SystemExit(f"{name}: sha256 {h.hexdigest()} != pinned {sha}")
    fh.seek(max(0, size - (1 << 20)))
    tail = fh.read()
results_rows = {"eval-part-0": 13299, "train-part-0": 100000, "train-part-1": 100000, "train-part-2": 53250}
results_size = {"eval-part-0": 14901913, "train-part-0": 103096455, "train-part-1": 161336915, "train-part-2": 30101422}
if name.endswith(".parquet"):  # whole metrics part
    if head != b"PAR1":
        raise SystemExit(f"{name}: no leading PAR1 magic")
    meta, _ = minipq.read_footer(tail, size)
    info = minipq.describe(meta)
    leaves = [l["name"] for l in info["leaves"]]
    if leaves != ["id", "json"] or info["num_rows"] != 1715 or len(info["row_groups"]) != 39:
        raise SystemExit(f"{name}: unexpected schema/rows {leaves} {info['num_rows']} {len(info['row_groups'])}")
elif name.endswith(".prefix.bin"):
    if head != b"PAR1":
        raise SystemExit(f"{name}: no leading PAR1 magic")
elif name.endswith(".footer.bin"):
    part = os.path.basename(name)[: -len(".footer.bin")]
    meta, _ = minipq.read_footer(tail, results_size[part])
    info = minipq.describe(meta)
    names = [l["name"] for l in info["leaves"]]
    if info["num_rows"] != results_rows[part] or "desc_metrics_id" not in names or "regcoil_metrics_id" not in names:
        raise SystemExit(f"{name}: unexpected results footer rows={info['num_rows']}")
print(f"validation=ok {name} bytes={size} sha256={sha}")
PY
}

total=0
while IFS=$'\t' read -r local_name url_path rstart rend size sha; do
  case "$local_name" in ''|'#'*) continue ;; esac
  dest="$DOWNLOAD_DIR/$local_name"
  total=$((total + size))
  if [ -s "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if validate "$local_name" "$dest" "$size" "$sha"; then
      echo "cache_hit $local_name"
      continue
    fi
    echo "cached $local_name failed validation; re-downloading"
    rm -f "$dest"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$dest" "$dest.part"
  if [ "$rstart" = "-" ]; then
    # whole file, resumable
    if [ -f "$dest.part" ] && [ "$(wc -c < "$dest.part")" -gt "$size" ]; then rm -f "$dest.part"; fi
    echo "[$(date -Is)] fetching $url_path ($size bytes, resumable)"
    curl --fail --location --silent --show-error -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$dest.part" "$FILE_BASE/$url_path"
  else
    # byte range of a pinned file (<= 13 MB); a server ignoring Range would exceed --max-filesize
    rm -f "$dest.part"
    echo "[$(date -Is)] fetching $url_path bytes $rstart-$((rend - 1)) ($size bytes)"
    curl --fail --location --silent --show-error \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((size + 1)) \
      --range "$rstart-$((rend - 1))" \
      --user-agent "$UA" --output "$dest.part" "$FILE_BASE/$url_path"
  fi
  validate "$local_name" "$dest.part" "$size" "$sha"
  mv "$dest.part" "$dest"
done < "$RESOURCES_TSV"

echo "[$(date -Is)] download done dataset=$DATASET_ID pinned_bytes=$total (+ dataset card)"
