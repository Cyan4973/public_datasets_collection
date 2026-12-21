#!/usr/bin/env bash
# Authoring-time discovery (NOT part of download/build/verify). Documents how
# the pinned tile list in sources.tsv was resolved; re-running it reproduces
# the selection as long as tileList.txt and the objects are unchanged.
#
# Rule (deterministic, tile-level, no pixel picking):
#   1. tileList.txt (pinned: 1,110,900 bytes, MD5/ETag
#      637fe75ddf7615ba853dd83caf05cd82, 26,450 GLO-30 Public tiles, sorted
#      by latitude band then longitude) is walked with a fixed stride:
#      1-based lines 1, 1+STRIDE, 1+2*STRIDE, ... (STRIDE=50 -> 529 candidates).
#   2. For each candidate, a 32 KiB range GET (64 KiB / 256 KiB / 1 MiB retries) of AUXFILES/<tile>_EDM.tif reads
#      the COG header plus the smallest overview (450 px tall); the overview is
#      decoded (edm_cog.py probe) and its code shares recorded.
#   3. A candidate is kept if the overview's most frequent code covers at most
#      OVERVIEW_MAX_SHARE (0.75) of the overview, the overview shows at least
#      4 distinct codes, and every value is in the documented 0..13 table.
#      (The full-resolution share is re-checked at build time against a hard
#      0.80 limit; on the probe tile N45E006 the overview over-estimated the
#      dominant share: 0.857 vs 0.825 full resolution.)
#   4. If more than TARGET (30) candidates pass, TARGET of them are taken at
#      evenly spaced ranks of the passing list (rank floor(i*n/TARGET), i=0..29),
#      so both hemispheres stay represented (tileList is sorted N00..N89 then
#      S01..S90). Each is pinned with the object size and S3 ETag (single-part
#      upload, = MD5 of the object) from the range response.
#
# Usage: bash discover.sh <scratch_dir>   (writes candidates.tsv + sources.tsv)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh <scratch_dir>}"
BASE="https://copernicus-dem-30m.s3.amazonaws.com"
STRIDE=50
TARGET=30
OVERVIEW_MAX_SHARE=0.75
UA="openzl-public-datasets-copdem-edm-discover/1.0"
mkdir -p "$OUT/hdr"

curl -fsS --user-agent "$UA" -o "$OUT/tileList.txt" "$BASE/tileList.txt"
got="$(md5sum "$OUT/tileList.txt" | awk '{print $1}')"
[[ "$got" = "637fe75ddf7615ba853dd83caf05cd82" ]] || { echo "tileList.txt changed (md5 $got)" >&2; exit 1; }

printf 'line\ttile\tkey\tsize_bytes\tmd5\twidth\theight\tov_dominant_code\tov_dominant_share\tov_distinct\tov_hist\n' > "$OUT/candidates.tsv"
awk -v s="$STRIDE" '(NR-1)%s==0{print NR"\t"$0}' "$OUT/tileList.txt" | tr -d '\r' |
while IFS=$'\t' read -r line dir; do
  tile="${dir%_DEM}"
  key="$dir/AUXFILES/${tile}_EDM.tif"
  hdrf="$OUT/hdr/$tile.hdr"
  for range in 0-32767 0-65535 0-262143 0-1048575; do
    curl -fsS --user-agent "$UA" --retry 5 --retry-delay 3 -r "$range" -D "$hdrf" -o "$OUT/hdr/$tile.bin" "$BASE/$key"
    if python3 -I "$RECIPE_DIR/scripts/edm_cog.py" probe "$OUT/hdr/$tile.bin" > "$OUT/hdr/$tile.json" 2>/dev/null; then break; fi
  done
  [[ -s "$OUT/hdr/$tile.json" ]] || { echo "probe failed for $tile" >&2; continue; }
  size="$(tr -d '\r' < "$hdrf" | awk -F'/' 'tolower($0) ~ /^content-range:/{print $2}')"
  etag="$(tr -d '\r' < "$hdrf" | awk -F': ' 'tolower($1)=="etag"{gsub(/"/,"",$2); print $2}')"
  python3 -I - "$OUT/hdr/$tile.json" "$line" "$tile" "$key" "$size" "$etag" >> "$OUT/candidates.tsv" <<'EOF'
import json, sys
j = json.load(open(sys.argv[1]))
line, tile, key, size, etag = sys.argv[2:7]
print("\t".join([line, tile, key, size, etag, str(j["ifd0"][0]), str(j["ifd0"][1]),
                 str(j["dominant_code"]), str(j["dominant_share"]), str(j["distinct"]),
                 json.dumps(j["hist"], separators=(",", ":"))]))
EOF
done

python3 -I - "$OUT/candidates.tsv" "$OUT/sources.tsv" "$TARGET" "$OVERVIEW_MAX_SHARE" <<'EOF'
import json, sys
cand, out, target, mx = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4])
rows = [l.rstrip("\n").split("\t") for l in open(cand)][1:]
keep = []
for r in rows:
    line, tile, key, size, md5, w, h, dc, ds, nd, hist = r
    hist = json.loads(hist)
    if float(ds) <= mx and int(nd) >= 4 and all(0 <= int(k) <= 13 for k in hist):
        keep.append(r)
print(f"candidates={len(rows)} passing={len(keep)} taking={min(target, len(keep))}", file=sys.stderr)
with open(out, "w") as fh:
    fh.write("tile\tfilename\tkey\tsize_bytes\tmd5\twidth\theight\ttilelist_line\tstratum\tov_dominant_code\tov_dominant_share\n")
    n = len(keep)
    picked = [keep[(i * n) // target] for i in range(target)] if n > target else keep
    for r in picked:
        line, tile, key, size, md5, w, h, dc, ds, nd, hist = r
        top = sorted(json.loads(hist).items(), key=lambda kv: -kv[1])[:2]
        stratum = "ov_top2_codes_" + "_".join(k for k, _ in top)
        fh.write("\t".join([tile, tile + "_EDM.tif", key, size, md5, w, h, line,
                            stratum, dc, ds]) + "\n")
EOF
echo "wrote $OUT/sources.tsv"
