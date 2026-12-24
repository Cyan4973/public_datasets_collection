#!/usr/bin/env bash
# Re-derive footers.tsv and sources.tsv from the Hugging Face tree API and the
# Parquet footers of GoldenCheetah/opendata-test at the pinned revision, then
# diff them against the committed pins (SHA-256 columns of sources.tsv are
# filled from the first full download and are ignored by the diff).
# Fetches about 20 MB (101 footers); not needed for download/build/verify.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
DATASET_ID="goldencheetah_hf_opendata_cycling_power_w_u16"
REVISION="351f8bcbc501db27c3b9b81a91752d6da4d4a3fc"
API="https://huggingface.co/api/datasets/GoldenCheetah/opendata-test/tree/$REVISION/data"
BASE="https://huggingface.co/datasets/GoldenCheetah/opendata-test/resolve/$REVISION/data"
WORK="$DATA_DIR/tmp/$DATASET_ID/discover"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$WORK" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1

for sub in timeseries activities; do
  curl -fsSL --retry 5 "$API/$sub" -o "$WORK/tree_$sub.json"
  python3 -I -c '
import json, sys
for t in json.load(open(sys.argv[1])):
    if t["type"] == "file" and t["path"].endswith(".parquet"):
        print(t["path"].rsplit("/", 1)[1][:-8], t["size"])
' "$WORK/tree_$sub.json" | while read -r part size; do
    tail="$WORK/${sub}_$part.tail"
    [[ -s "$tail" ]] && continue
    curl -fsSL --retry 5 -r "$((size - 8))-$((size - 1))" "$BASE/$sub/$part.parquet" -o "$WORK/last8"
    flen="$(python3 -I -c 'import struct,sys; b=open(sys.argv[1],"rb").read(); assert b[4:]==b"PAR1"; print(struct.unpack("<I",b[:4])[0])' "$WORK/last8")"
    curl -fsSL --retry 5 -r "$((size - 8 - flen))-$((size - 1))" "$BASE/$sub/$part.parquet" -o "$tail.part"
    mv "$tail.part" "$tail"
  done
done

python3 -I "$RECIPE_DIR/scripts/select_chunks.py" "$WORK" "$WORK/footers.tsv" "$WORK/sources.tsv"
diff "$WORK/footers.tsv" "$RECIPE_DIR/footers.tsv"
diff <(cut -f1-7 "$WORK/sources.tsv") <(cut -f1-7 "$RECIPE_DIR/sources.tsv")
echo "discover OK: pinned footers.tsv and sources.tsv re-derived"
