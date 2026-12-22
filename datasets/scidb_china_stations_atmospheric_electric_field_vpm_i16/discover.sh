#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Not part of the download/build path.
# Usage: bash discover.sh <output_dir>   (writes listings + a regenerated sources.tsv there)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh <output_dir>}"
mkdir -p "$OUT"
API="https://www.scidb.cn/api/gin-sdb-filetree"
UA="openzl-public-datasets-scidb-efield-discover/1.0"

# dataset_key  dataSetId  doi  directories (V1 paths)
DATASETS=(
  "space02503|166c3a324c394d6c955bcb83fdc7df4f|10.57760/sciencedb.space.02503|/V1/台站数据/123,/V1/台站数据/124,/V1/台站数据/24"
  "space0033x|01e5136d90c643048addb91e96a7f1b3|10.57760/sciencedb.space.0033x|/V1/data/023台站8月-11月,/V1/data/123台站8月-11月,/V1/data/185台站8月-11月"
)

for entry in "${DATASETS[@]}"; do
  IFS='|' read -r key dsid doi dirs <<<"$entry"
  curl -fsS --max-time 120 --user-agent "$UA" \
    "$API/getAllUrl?dataSetId=$dsid&version=V1" -o "$OUT/getAllUrl_$key.txt"
  curl -fsS --max-time 60 "https://api.datacite.org/dois/$doi" -o "$OUT/datacite_$key.json"
  IFS=',' read -r -a dirarr <<<"$dirs"
  n=0
  for d in "${dirarr[@]}"; do
    body=$(python3 -I -c 'import json,sys; print(json.dumps({"dataSetId":sys.argv[1],"version":"V1","path":sys.argv[2],"lastIndex":0,"pageSize":1000},ensure_ascii=False))' "$dsid" "$d")
    curl -fsS --max-time 120 --user-agent "$UA" -X POST -H 'Content-Type: application/json' \
      --data-binary "$body" "$API/public/file/childrenFileListByPath" -o "$OUT/list_${key}_$n.json"
    n=$((n + 1))
  done
done

python3 -I "$RECIPE_DIR/scripts/efield.py" make-sources --discovery-dir "$OUT" --out "$OUT/sources.tsv"
echo "wrote $OUT/sources.tsv"
