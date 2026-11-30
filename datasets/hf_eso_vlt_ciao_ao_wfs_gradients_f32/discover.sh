#!/usr/bin/env bash
# Discovery (not part of the download/build path): walk every tar shard's member
# headers with 512-byte range GETs and write the full member table. The pinned
# selection in members.tsv was derived from this table plus labels.csv by
# scripts/select_members.py. Usage: bash discover.sh OUT_DIR
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh OUT_DIR}"
REV="bae8db0a4f1989458f23bc8a8108925da846ea14"
BASE="https://huggingface.co/datasets/Emulated-Inc/sci-vlt-turbulence-from-ao-telemetry/resolve/$REV"
mkdir -p "$OUT"
curl -sSf --max-time 60 "https://huggingface.co/api/datasets/Emulated-Inc/sci-vlt-turbulence-from-ao-telemetry/tree/$REV" > "$OUT/tree.json"
python3 -I -c '
import json,sys
for f in json.load(open(sys.argv[1])):
    if f["path"].endswith(".tar"): print(f["path"][:-4], f["size"])
' "$OUT/tree.json" > "$OUT/shards.txt"
pids=()
while read -r shard size; do
  python3 -I "$HERE/scripts/walk_tar.py" "$shard" "$BASE/$shard.tar" "$size" > "$OUT/$shard.members.tsv" &
  pids+=("$!")
done < "$OUT/shards.txt"
for p in "${pids[@]}"; do wait "$p"; done
cat "$OUT"/train-*.members.tsv > "$OUT/all_members.tsv"
wc -l "$OUT/all_members.tsv"
