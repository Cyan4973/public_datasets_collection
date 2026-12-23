#!/usr/bin/env bash
# Regenerate the pinned tables of this recipe from the live source (metadata
# only: the RMM record, 12 x 64 KiB archive tails and 12 central directories,
# about 1.4 MB in total). Not part of the acceptance path; documents how
# zip_archives.tsv, selection.tsv and bullet_roster.tsv were derived.
#
#   bash discover.sh [OUT_DIR]   (default /tmp/autocollect/<id>/discover)
#
# zip_archives.tsv rows 1-3 (archive, size, sha256) come from the RMM record;
# the remaining columns and the other tables are derived by evo_tool.py.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="nist_mds2_3979_evofinder_bullet_lea_x3p_height_f32"
OUT="${1:-/tmp/autocollect/$DATASET_ID/discover}"
TOOL="$RECIPE_DIR/scripts/evo_tool.py"
# shellcheck source=scripts/fetch_lib.sh
source "$RECIPE_DIR/scripts/fetch_lib.sh"
mkdir -p "$OUT/meta"

evo_curl_get "$EVO_RMM_URL" "$OUT/record.json" 5000000
python3 - "$OUT/record.json" "$OUT/inventory.tsv" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))["ResultData"][0]
rows = sorted((c["filepath"], c["size"], c["checksum"]["hash"]) for c in r["components"]
              if c.get("filepath", "").startswith("Group") and c["filepath"].endswith(".zip"))
with open(sys.argv[2], "w") as f:
    f.write("archive\tsize_bytes\tsha256\n")
    for row in rows:
        f.write("\t".join(map(str, row)) + "\n")
print(f"group archives: {len(rows)}")
EOF
python3 "$TOOL" check-record --record "$OUT/record.json" --archives "$OUT/inventory.tsv"
tail -n +2 "$OUT/inventory.tsv" | while IFS=$'\t' read -r archive size _sha; do
  evo_fetch_directory "$TOOL" "$OUT/meta" "$archive" "$size"
done
python3 "$TOOL" derive --meta-dir "$OUT/meta" --inventory "$OUT/inventory.tsv" \
  --archives-out "$OUT/zip_archives.tsv" --selection-out "$OUT/selection.tsv" \
  --roster-out "$OUT/bullet_roster.tsv"
echo "review, then copy $OUT/{zip_archives,selection,bullet_roster}.tsv into $RECIPE_DIR/"
