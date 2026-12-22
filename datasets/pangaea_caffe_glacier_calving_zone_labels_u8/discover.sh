#!/usr/bin/env bash
# Documentation/maintenance helper (not part of download/build): regenerate
# scripts/members.tsv from the live PANGAEA zip using only metadata-sized requests:
#   1. the central directory + EOCD tail (394,733 bytes),
#   2. multipart range GETs of the first 600 bytes of each of the 681 zone members
#      (7 requests x <=100 ranges, ~490 KB) to read local header length + PNG IHDR.
# Scratch goes to a temp dir; only scripts/members.tsv is written in the recipe.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
URL="https://download.pangaea.de/dataset/940950/files/data_raw.zip"
CD_OFFSET=2858255282
ZIP_SIZE=2858650015
TMP="$(mktemp -d /tmp/caffe_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

curl -fsSL --retry 5 -r "${CD_OFFSET}-$((ZIP_SIZE - 1))" -o "$TMP/tail.bin" "$URL"
python3 -I - "$TMP/tail.bin" "$TMP" "$RECIPE_DIR/scripts" <<'EOF'
import sys, os
sys.path.insert(0, sys.argv[3])
import caffe_zones as cz
tail = open(sys.argv[1], "rb").read()
cd = cz.parse_eocd_cd(tail, cz.CD_OFFSET)
offs = sorted(e["local_header_offset"] for n, e in cd["entries"].items()
              if n.startswith("data_raw/zones/") and n.endswith("_zones.png"))
for i in range(0, len(offs), 100):
    with open(os.path.join(sys.argv[2], "ranges_%02d.txt" % (i // 100)), "w") as fh:
        fh.write(",".join("%d-%d" % (o, o + 599) for o in offs[i:i + 100]))
EOF
parts=()
for rf in "$TMP"/ranges_*.txt; do
  out="${rf%.txt}.multipart"
  curl -fsSL --retry 5 -r "$(cat "$rf")" -o "$out" "$URL"
  parts+=("$out")
done
python3 -I "$RECIPE_DIR/scripts/discover.py" "$TMP/tail.bin" "$RECIPE_DIR/scripts/members.tsv" "${parts[@]}"
