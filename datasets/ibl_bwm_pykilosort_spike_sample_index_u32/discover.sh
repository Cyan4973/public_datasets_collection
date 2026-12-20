#!/usr/bin/env bash
# One-shot discovery (not part of the download path): list every object under
# data/<lab>/Subjects/ for the 12 IBL labs with anonymous S3 ListObjectsV2
# (keyset continuation tokens, no delimiter), then let
# scripts/select_insertions.py pick the pinned probe insertions of the
# #2024-05-06# pykilosort 1.7.0 re-run and write sources.tsv (after fetching
# the small .ap.meta sidecars and the pykilosort log heads of all
# size-eligible insertions). download.sh only reads sources.tsv.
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
SEL="$RECIPE_DIR/scripts/select_insertions.py"
# pass 1: .ap.meta and #2024-05-06# pykilosort log keys of every size-eligible insertion.
# Metas are fetched whole (~18 KB); logs only their first 8 KiB (the version line is line 1).
# '#' in keys is percent-encoded as %23 (a raw '#' would be dropped as a URL fragment).
python3 -I "$SEL" --pages "$OUT/pages" --out /dev/null --report /dev/null --emit-keys "$OUT/fetch_keys.txt"
while IFS= read -r key; do
  case "$key" in *.meta) dest="$OUT/metas/$key"; range="" ;; *) dest="$OUT/logs/$key"; range="-r 0-8191" ;; esac
  [ -s "$dest" ] && continue
  mkdir -p "$(dirname "$dest")"
  # shellcheck disable=SC2086
  curl -fsS --retry 5 --retry-delay 2 --max-time 120 $range -o "$dest.part" "$BUCKET/${key//\#/%23}"
  mv "$dest.part" "$dest"
done < "$OUT/fetch_keys.txt"
# pass 2: gate metas and log heads, pin the selection
python3 -I "$SEL" --pages "$OUT/pages" --meta-dir "$OUT/metas" --log-dir "$OUT/logs" \
  --out "$RECIPE_DIR/sources.tsv" --report "$OUT/discovery_report.txt"
