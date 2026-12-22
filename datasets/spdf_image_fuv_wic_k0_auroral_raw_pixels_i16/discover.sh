#!/usr/bin/env bash
# Documents how sources.tsv was resolved (not run by download/build): list the
# HDRL S3 mirror of SPDF/CDAWeb im_k0_wic for 2000-2005 and print the pinned
# row (key, filename, size, ETag, LastModified) for each selected day, so the
# pins can be re-checked against the live bucket. Metadata only (ListObjectsV2).
#
# Day choice (2026-12-21): three whole days per year, roughly four months
# apart, chosen among days whose HV_MCP was at its operating level for most of
# the day (checked with small range reads of the VXR/HV records). Avoided:
# April-May 2000 commissioning files (half-frame mode, HV ramping), days with
# the camera high voltage off (e.g. 20011004, 20020402, 20021002, 20030327:
# HV_MCP 0-10 V, dark bias frames only), tiny partial days, the 359 MB 2002
# outlier file, and adjacent days.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com"
OUT="$(mktemp -d)"
for y in 2000 2001 2002 2003 2004 2005; do
  next_marker=""
  i=0
  while :; do
    url="$BUCKET/?list-type=2&prefix=spdf/cdaweb/data/image/fuv/wic_k0/$y/"
    if [[ -n "$next_marker" ]]; then
      url="$url&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$next_marker")"
    fi
    curl -fsS --max-time 60 "$url" > "$OUT/list_${y}_$i.xml"
    next_marker="$(grep -o '<NextContinuationToken>[^<]*' "$OUT/list_${y}_$i.xml" | sed 's/<NextContinuationToken>//' || true)"
    i=$((i + 1))
    [[ -n "$next_marker" ]] || break
  done
done
python3 -I - "$OUT" "$RECIPE_DIR/sources.tsv" <<'EOF'
import glob, re, sys
out, pinned = sys.argv[1], sys.argv[2]
live = {}
for p in glob.glob(out + "/list_*.xml"):
    x = open(p).read()
    for c in re.findall(r"<Contents>(.*?)</Contents>", x, re.S):
        k = re.search(r"<Key>(.*?)</Key>", c).group(1)
        live[k] = (re.search(r"<Size>(.*?)</Size>", c).group(1),
                   re.search(r"<ETag>(.*?)</ETag>", c).group(1).replace("&quot;", "").strip('"'),
                   re.search(r"<LastModified>(.*?)</LastModified>", c).group(1))
print(f"listed {len(live)} im_k0_wic objects for 2000-2005")
bad = 0
for line in open(pinned).read().splitlines()[1:]:
    k, fn, size, etag, lm = line.split("\t")
    got = live.get(k)
    state = "ok" if got == (size, etag, lm) else f"CHANGED live={got}"
    bad += state != "ok"
    print(f"{fn}\t{size}\t{etag}\t{state}")
sys.exit(1 if bad else 0)
EOF
