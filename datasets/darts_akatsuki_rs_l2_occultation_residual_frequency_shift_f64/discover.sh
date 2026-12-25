#!/usr/bin/env bash
# Documentation of how products.tsv and volumes.tsv were resolved (2026-12-25).
# Not part of the acquisition path: download.sh/build.sh/verify.sh use only the
# pinned tables. Running this re-lists the archive and re-reads the 84 small
# detached labels (~1 MB) and HEADs the five zips, printing a fresh
# products.tsv / volumes.tsv to stdout-side files under a scratch directory so
# they can be diffed against the pinned copies.
set -euo pipefail
BASE="https://data.darts.isas.jaxa.jp/pub/pds3/vco-v-rs-3-occ-v1.0"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$(mktemp -d)}"
mkdir -p "$OUT/lbl"
: > "$OUT/lblist.txt"
printf 'volume\turl\tsize_bytes\tlast_modified\tetag\n' > "$OUT/volumes.tsv"
for v in 1001 1002 1003 1004 1005; do
  hdr="$(curl -fsSI --max-time 60 "$BASE/vcors_$v.zip" | tr -d '\r')"
  size="$(awk -F': ' 'tolower($1)=="content-length"{print $2}' <<<"$hdr")"
  lm="$(awk -F': ' 'tolower($1)=="last-modified"{print $2}' <<<"$hdr")"
  et="$(awk -F': ' 'tolower($1)=="etag"{gsub(/"/,"",$2); print $2}' <<<"$hdr")"
  printf 'vcors_%s\t%s\t%s\t%s\t%s\n' "$v" "$BASE/vcors_$v.zip" "$size" "$lm" "$et" >> "$OUT/volumes.tsv"
  for f in $(curl -fsSL --max-time 60 "$BASE/vcors_$v/data/l2/" | grep -oE 'rs_[0-9]{8}_[0-9]{6}_[a-z0-9]+_l2_v10\.lbl' | sort -u); do
    curl -fsSL --max-time 60 -o "$OUT/lbl/$f" "$BASE/vcors_$v/data/l2/$f"
    echo "$v $f" >> "$OUT/lblist.txt"
  done
done
python3 -I -B - "$OUT" <<'EOF'
import re, sys
out = sys.argv[1]
rows = ["volume\tproduct\tstation\tfile_records\tstart_time\tstop_time\tselected"]
for line in open(f"{out}/lblist.txt"):
    v, f = line.split()
    t = open(f"{out}/lbl/{f}", encoding="ascii").read()
    g = lambda k: re.search(r"^\s*" + re.escape(k) + r"\s*=\s*(.+?)\s*$", t, re.M).group(1).strip('"')
    st = g("VCO:GROUND_STATION")
    rows.append("\t".join(["vcors_" + v, f[:-4], st, g("FILE_RECORDS"), g("START_TIME"), g("STOP_TIME"), "1" if st == "UDSC64" else "0"]))
open(f"{out}/products.tsv", "w").write("\n".join(rows) + "\n")
EOF
diff "$RECIPE_DIR/products.tsv" "$OUT/products.tsv" && echo "products.tsv unchanged"
diff "$RECIPE_DIR/volumes.tsv" "$OUT/volumes.tsv" && echo "volumes.tsv unchanged"
