#!/usr/bin/env bash
# Download six pinned ConStellaration vmecpp_wout parquet parts (vacuum VMEC++ equilibria)
# from the Hugging Face dataset at a pinned commit, validating license, size, SHA-256,
# parquet magic and footer row count.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="proxima-fusion/constellaration"
REV="3346beff09e2e57f2b568d49e08e899c82900367"
API_URL="https://huggingface.co/api/datasets/$REPO/revision/$REV"
CARD_URL="https://huggingface.co/datasets/$REPO/raw/$REV/README.md"
FILE_BASE="https://huggingface.co/datasets/$REPO/resolve/$REV/vmecpp_wout"
PARTS_TSV="$RECIPE_DIR/parts.tsv"
UA="openzl-public-datasets-constellaration/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID rev=$REV"

fetch_small() {  # url dest maxbytes
  if [ -s "$2" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then return 0; fi
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

fetch_small "$API_URL" "$DOWNLOAD_DIR/dataset_revision.json" 50000000
fetch_small "$CARD_URL" "$DOWNLOAD_DIR/README.dataset_card.md" 5000000

python3 -I - "$DOWNLOAD_DIR/dataset_revision.json" "$DOWNLOAD_DIR/README.dataset_card.md" "$REV" "$PARTS_TSV" <<'PY'
import json, sys
rev_path, card_path, rev, parts_tsv = sys.argv[1:5]
d = json.load(open(rev_path, encoding="utf-8"))
if d.get("sha") != rev:
    raise SystemExit(f"revision mismatch: {d.get('sha')!r}")
if d.get("private") or d.get("gated") not in (False, None):
    raise SystemExit(f"dataset is private or gated: private={d.get('private')} gated={d.get('gated')}")
lic = (d.get("cardData") or {}).get("license")
if str(lic).lower() != "mit":
    raise SystemExit(f"cardData license changed: {lic!r}")
names = {s.get("rfilename") for s in d.get("siblings", [])}
for line in open(parts_tsv, encoding="utf-8"):
    if line.startswith("#") or not line.strip():
        continue
    name = line.split("\t")[0]
    if f"vmecpp_wout/{name}" not in names:
        raise SystemExit(f"pinned part missing from revision listing: {name}")
card = open(card_path, encoding="utf-8").read()
if "**License:** MIT" not in card or "license: mit" not in card:
    raise SystemExit("dataset card no longer states the MIT license")
if "vmecpp_wout" not in card or "Vacuum" not in card:
    raise SystemExit("dataset card no longer documents the vacuum vmecpp_wout config")
print(f"metadata_validation=ok rev={rev} license=mit gated=False parts_listed=ok")
PY

validate_part() {  # path size sha rows
  python3 -I - "$RECIPE_DIR/scripts" "$1" "$2" "$3" "$4" <<'PY'
import hashlib, os, sys
sys.path.insert(0, sys.argv[1])
import minipq
path, size, sha, rows = sys.argv[2], int(sys.argv[3]), sys.argv[4], int(sys.argv[5])
actual = os.path.getsize(path)
if actual != size:
    raise SystemExit(f"{path}: size {actual} != {size}")
h = hashlib.sha256()
with open(path, "rb") as fh:
    if fh.read(4) != b"PAR1":
        raise SystemExit(f"{path}: not a parquet file (no leading PAR1)")
    fh.seek(0)
    while block := fh.read(16 << 20):
        h.update(block)
    if h.hexdigest() != sha:
        raise SystemExit(f"{path}: sha256 {h.hexdigest()} != {sha}")
    fh.seek(size - (1 << 20))
    tail = fh.read()
meta, _ = minipq.read_footer(tail, size)
info = minipq.describe(meta)
names = [l["name"] for l in info["leaves"]]
if names != ["plasma_config_id", "id", "json"] or info["num_rows"] != rows:
    raise SystemExit(f"{path}: unexpected parquet schema/rows {names} {info['num_rows']}")
print(f"part_validation=ok {os.path.basename(path)} bytes={size} rows={rows} sha256={sha}")
PY
}

while IFS=$'\t' read -r name size sha rows; do
  case "$name" in ''|'#'*) continue ;; esac
  dest="$DOWNLOAD_DIR/$name"
  if [ -s "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if validate_part "$dest" "$size" "$sha" "$rows"; then
      echo "cache_hit $name"
      continue
    fi
    echo "cached $name failed validation; re-downloading"
    rm -f "$dest"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$dest" "$dest.part"
  if [ -f "$dest.part" ] && [ "$(wc -c < "$dest.part")" -gt "$size" ]; then rm -f "$dest.part"; fi
  echo "[$(date -Is)] fetching $name ($size bytes)"
  curl --fail --location --silent --show-error -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$dest.part" "$FILE_BASE/$name"
  validate_part "$dest.part" "$size" "$sha" "$rows"
  mv "$dest.part" "$dest"
done < "$PARTS_TSV"

total=0
while IFS=$'\t' read -r name size sha rows; do
  case "$name" in ''|'#'*) continue ;; esac
  total=$((total + size))
done < "$PARTS_TSV"
echo "[$(date -Is)] download done dataset=$DATASET_ID parquet_bytes=$total"
