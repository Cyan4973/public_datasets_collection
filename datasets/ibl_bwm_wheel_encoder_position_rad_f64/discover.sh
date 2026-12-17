#!/usr/bin/env bash
# One-shot discovery (not part of the download path): list every object under
# data/<lab>/Subjects/ for the 12 IBL labs with anonymous S3 ListObjectsV2
# (keyset continuation tokens, no delimiter), then let scripts/select_sessions.py
# pick the pinned sessions and write sources.tsv.
#   usage: bash discover.sh <scratch_dir>
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh <scratch_dir>}"
BUCKET="https://ibl-brain-wide-map-public.s3.amazonaws.com"
LABS="angelakilab churchlandlab churchlandlab_ucla cortexlab danlab hausserlab hoferlab mainenlab mrsicflogellab steinmetzlab wittenlab zadorlab"
mkdir -p "$OUT/pages"
urlenc() { python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$1"; }
for lab in $LABS; do
  n=0; cont=""
  while :; do
    n=$((n+1)); page="$OUT/pages/$lab.$(printf %05d $n).xml"
    if [ ! -s "$page" ]; then
      url="$BUCKET/?list-type=2&prefix=data/$lab/Subjects/"
      [ -n "$cont" ] && url="$url&continuation-token=$(urlenc "$cont")"
      curl -fsS --retry 5 --retry-delay 2 --max-time 120 -o "$page.part" "$url"
      mv "$page.part" "$page"
    fi
    cont="$(python3 -I -c 'import re,sys;t=open(sys.argv[1]).read();m=re.search(r"<NextContinuationToken>([^<]*)</NextContinuationToken>",t);print(m.group(1) if m and "<IsTruncated>true</IsTruncated>" in t else "")' "$page")"
    [ -z "$cont" ] && break
  done
  echo "$lab pages=$n"
done
python3 -I "$RECIPE_DIR/scripts/select_sessions.py" --pages "$OUT/pages" --out "$RECIPE_DIR/sources.tsv" --report "$OUT/discovery_report.txt"
