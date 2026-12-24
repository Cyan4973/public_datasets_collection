#!/usr/bin/env bash
# Documents how packs.tsv was resolved (metadata only, no payload download).
#
# Queries the Hugging Face tree API of Kaszanas/SC2EGSet at the pinned revision
# and selects every per-tournament replaypack zip whose outer size is
# <= 160,000,000 bytes (the merged 9.5 GB sc2egset_merged.zip is excluded).
# Output: packs.tsv with columns name, size_bytes, sha256 (HF LFS oid).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REV="263db0964102b1dc820589132629686e1ab654a8"
MAX_PACK_BYTES=160000000
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fsSL --max-time 120 -o "$TMP/tree.json" \
  "https://huggingface.co/api/datasets/Kaszanas/SC2EGSet/tree/$REV?recursive=true"
python3 -I - "$TMP/tree.json" "$MAX_PACK_BYTES" > "$RECIPE_DIR/packs.tsv" <<'EOF'
import json, re, sys
tree = json.load(open(sys.argv[1]))
limit = int(sys.argv[2])
rows = []
for e in tree:
    p = e["path"]
    if e.get("type") != "file" or not re.fullmatch(r"20\d\d_[A-Za-z0-9_]+\.zip", p):
        continue
    lfs = e.get("lfs") or {}
    if not lfs.get("oid") or e["size"] > limit:
        continue
    rows.append((p[:-4], e["size"], lfs["oid"]))
rows.sort()
print("name\tsize_bytes\tsha256")
for r in rows:
    print("%s\t%d\t%s" % r)
sys.stderr.write("selected %d packs, %d bytes\n" % (len(rows), sum(r[1] for r in rows)))
EOF
sha256sum "$RECIPE_DIR/packs.tsv"
