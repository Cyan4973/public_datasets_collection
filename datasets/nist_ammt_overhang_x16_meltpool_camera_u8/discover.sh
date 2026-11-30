#!/usr/bin/env bash
# Re-derive sources.tsv (one row per layer member of the ten
# MPMcameraTIF_Lxxx-yyy.zip archives of NIST mds2-2309) from small metadata
# requests only: the data.nist.gov RMM record (sizes, sha256) and the last
# 131,072 bytes of each zip (EOCD + central directory).  Writes the result to
# $DATA_DIR/downloads/<id>/discover/sources.tsv and diffs it against the
# committed sources.tsv; pass --write to replace the committed file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_ammt_overhang_x16_meltpool_camera_u8"
WORK="$DATA_ROOT/downloads/$DATASET_ID/discover"
RMM_URL="https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-2309"
BASE_URL="https://data.nist.gov/od/ds/ark:/88434/mds2-2309"
TAIL_BYTES=131072
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$WORK/tails"
CURL=(curl --globoff --fail --silent --show-error --location --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300)

"${CURL[@]}" -o "$WORK/rmm_record.json" "$RMM_URL"
python3 -I - "$WORK/rmm_record.json" > "$WORK/zips.tsv" <<'EOF'
import json, sys
rec = json.load(open(sys.argv[1]))["ResultData"][0]
assert rec["license"] == "https://www.nist.gov/open/license", rec["license"]
for c in sorted(rec["components"], key=lambda c: c.get("filepath", "")):
    f = c.get("filepath", "")
    if f.startswith("MPMcameraTIF_L") and f.endswith(".zip"):
        print("%s\t%d\t%s" % (f, c["size"], c["checksum"]["hash"]))
EOF
[[ "$(wc -l < "$WORK/zips.tsv")" == 10 ]] || { echo "FATAL: expected 10 MPMcameraTIF zips" >&2; exit 1; }

{
  printf 'layer\tmember_name\tzip_name\tzip_size\tzip_sha256\tlocal_header_offset\tcompressed_size\tuncompressed_size\tcrc32\tmethod\n'
  while IFS=$'\t' read -r name size sha; do
    "${CURL[@]}" --range "$((size - TAIL_BYTES))-$((size - 1))" -o "$WORK/tails/$name.tail" "$BASE_URL/$name"
    [[ "$(stat -c %s "$WORK/tails/$name.tail")" == "$TAIL_BYTES" ]] || { echo "FATAL: short tail for $name" >&2; exit 1; }
    python3 -I "$RECIPE_DIR/scripts/zipdir.py" rows "$name" "$size" "$sha" "$WORK/tails/$name.tail"
  done < "$WORK/zips.tsv"
} > "$WORK/sources.tsv"
echo "discovered $(($(wc -l < "$WORK/sources.tsv") - 1)) members -> $WORK/sources.tsv"

if [[ "${1:-}" == "--write" ]]; then
  cp "$WORK/sources.tsv" "$RECIPE_DIR/sources.tsv"
  echo "wrote $RECIPE_DIR/sources.tsv"
elif [[ -f "$RECIPE_DIR/sources.tsv" ]]; then
  diff -u "$RECIPE_DIR/sources.tsv" "$WORK/sources.tsv" && echo "sources.tsv unchanged"
fi
