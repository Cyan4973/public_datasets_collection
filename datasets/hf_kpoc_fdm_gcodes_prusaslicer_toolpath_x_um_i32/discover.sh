#!/usr/bin/env bash
# Regenerate shards.tsv and selection.tsv from the live HF repository at the
# pinned commit. Documentation of how the pins were resolved; download.sh does
# NOT run this. Network use: the HF tree API page, a 4 MB prefix of
# metadata.jsonl and ~2,500 small (<= 8 KiB) range GETs walking the tar
# headers of shards gcodes_0001..0010 (one process per shard, ~2-10 min).
#
# Usage: bash discover.sh [OUT_DIR]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_kpoc_fdm_gcodes_prusaslicer_toolpath_x_um_i32"
OUT="${1:-/tmp/autocollect/$DATASET_ID/discover}"
# shellcheck source=scripts/fetch_lib.sh
source "$RECIPE_DIR/scripts/fetch_lib.sh"
mkdir -p "$OUT"

fdm_curl_get "$FDM_TREE_URL" "$OUT/tree_data.json" 5000000
python3 - "$OUT/tree_data.json" "$FDM_FIRST_SHARD" "$FDM_LAST_SHARD" > "$OUT/shards.tsv" <<'EOF'
import json, sys
tree = json.load(open(sys.argv[1]))
first, last = int(sys.argv[2]), int(sys.argv[3])
by = {e["path"]: e for e in tree}
print("shard\tsize\tlfs_sha256")
for i in range(first, last + 1):
    e = by[f"data/gcodes_{i:04d}.tar"]
    print(f"gcodes_{i:04d}.tar\t{e['size']}\t{e['lfs']['oid']}")
EOF

# Metadata rows are ordered by shard_file; 4 MB covers far beyond shard 10.
fdm_curl_range "$FDM_BASE/metadata.jsonl" 0 3999999 "$OUT/meta_head.bin" "$OUT/meta_head.headers"
python3 - "$OUT/meta_head.bin" "$FDM_LAST_SHARD" "$OUT/metadata_prefix.jsonl" <<'EOF'
import json, sys
data = open(sys.argv[1], "rb").read()
last = f"gcodes_{int(sys.argv[2]):04d}.tar"
end = 0
pos = 0
for ln in data.split(b"\n")[:-1]:
    pos += len(ln) + 1
    s = json.loads(ln)["shard_file"]
    if s > last:
        break
    end = pos
else:
    raise SystemExit("prefix too short")
open(sys.argv[3], "wb").write(data[:end])
import hashlib
print(f"META_PREFIX_BYTES={end} META_PREFIX_SHA256={hashlib.sha256(data[:end]).hexdigest()}")
EOF

pids=()
while IFS=$'\t' read -r shard size _lfs; do
  python3 "$RECIPE_DIR/scripts/discover_members.py" --base "$FDM_BASE" \
    --shard "$shard=$size" --out "$OUT/walk_${shard%.tar}.tsv" > "$OUT/walk_${shard%.tar}.log" 2>&1 &
  pids+=("$!")
done < <(tail -n +2 "$OUT/shards.tsv")
for p in "${pids[@]}"; do wait "$p"; done
{
  printf 'shard\tmember\tdata_offset\tsize\theader_offset\n'
  for f in "$OUT"/walk_gcodes_*.tsv; do tail -n +2 "$f"; done
} > "$OUT/tar_members.tsv"
python3 "$RECIPE_DIR/scripts/fdm_tool.py" derive --meta "$OUT/metadata_prefix.jsonl" \
  --members "$OUT/tar_members.tsv" --first "$FDM_FIRST_SHARD" --last "$FDM_LAST_SHARD" \
  --out "$OUT/selection.tsv"
echo "wrote $OUT/shards.tsv $OUT/selection.tsv (gcode_sha256 is filled after the first full download)"
